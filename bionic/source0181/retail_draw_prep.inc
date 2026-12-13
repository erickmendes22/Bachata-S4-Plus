// SPDX-License-Identifier: GPL-2.0-or-later
// Daedalus owned PM4 checkpoints and immutable program templates.
// Speculation reads locked physical backing only; live CP is authoritative.
struct PipelineCache::RetailPreparation {
    struct Known {
        Shader::Info info;
        Shader::StageSpecialization spec;
        Shader::RuntimeInfo live_runtime;
        Shader::Backend::Bindings live_start;
        vk::ShaderModule module{};
        size_t permutation{};
        std::vector<u32> fetch_code;
        Known(const Shader::Info& source, const Shader::StageSpecialization& live,
              const Shader::StageSpecialization& stored, vk::ShaderModule handle, size_t index)
            : info(source), spec(stored), live_runtime(live.runtime_info), live_start(live.start),
              module(handle), permutation(index), fetch_code(live.fetch_shader_data.captured_code) {
            spec.info = &info;
            spec.fetch_shader_data = live.fetch_shader_data;
        }
    };
    std::mutex mutex;
    using Variants = std::vector<std::shared_ptr<const Known>>;
    std::unordered_map<VAddr, std::shared_ptr<const Variants>> known;
    size_t variant_count{};
    const unsigned worker_count=[] {
        unsigned available=std::thread::hardware_concurrency();
#ifdef __linux__
        cpu_set_t allowed{};
        if(sched_getaffinity(0,sizeof(allowed),&allowed)==0) available=CPU_COUNT(&allowed);
#endif
        return std::clamp(available/2,1u,8u);
    }();
    BachataPreparedSharps::Worker workers{worker_count,[](unsigned index){
        Common::SetCurrentThreadName(("bb:DrawPrep"+std::to_string(index)).c_str());
    }};
    BachataPreparedSharps::Worker scanner{1,[](unsigned){
        Common::SetCurrentThreadName("bb:DrawScan");
    }};
    u64 draws{},hits{},input_reuses{},merged_ranges{};
    u64 attempts{}, accepted{}, rejected{};
};
BachataPreparedSharps::Worker* PipelineCache::RetailWorkers() {
    return retail_preparation ? &retail_preparation->workers : nullptr;
}
struct PipelineCache::PreparedDraw {
    struct Stage {
        std::shared_ptr<const RetailPreparation::Known> known;
        std::vector<u32> flat;
        std::vector<AmdGpu::Buffer> vertices;
        u64 generation{};
    };
    std::array<Stage, MaxShaderStages> stages;
    GraphicsPipelineKey key{};
    u64 checksum{};
    bool complete{};
    std::shared_ptr<RetailInputs> inputs;
};
struct PipelineCache::PreparationBatch {
    std::mutex mutex;
    std::map<size_t,std::shared_ptr<const PreparedDraw>> ready;
    std::atomic<size_t> consumed{};
    std::vector<u32> words;
};
namespace {
bool RetailReadVertex(const Shader::Info& info,const Shader::Gcn::VertexAttribute& attr,AmdGpu::Buffer& out) {
    const auto ud=info.user_data;
    if(attr.sgpr_base==Shader::IR::NumScalarRegs) {
        if(size_t(attr.dword_offset)+sizeof(out)/4>ud.size()) return false;
        std::memcpy(&out,ud.data()+attr.dword_offset,sizeof(out));
    } else {
        if(size_t(attr.sgpr_base)+2>ud.size()) return false;
        u64 ptr{};
        std::memcpy(&ptr,ud.data()+attr.sgpr_base,sizeof(ptr));
        ptr &= 0xFFFFFFFFFFFFULL;
        if(!ptr || !Core::Memory::Instance()->TryReadBacking(ptr+u64(attr.dword_offset)*4,&out,sizeof(out))) return false;
    }
    out.base_address+=attr.inst_offset;
    if(attr.data_format) {out.data_format=attr.data_format;out.num_format=attr.num_format;}
    return true;
}
bool RetailFetchMatches(const Shader::Info& info,std::span<const u32> code,bool live_read=false) {
    if(!info.has_fetch_shader) return code.empty();
    if(code.empty() || size_t(info.fetch_shader_sgpr_base)+2>info.user_data.size()) return false;
    VAddr address{};
    std::memcpy(&address,info.user_data.data()+info.fetch_shader_sgpr_base,sizeof(address));
    std::array<u32,1024> live;
    if(code.size()>live.size()) return false;
    return Core::Memory::Instance()->TryReadBacking(address,live.data(),code.size_bytes()) &&
           std::memcmp(live.data(),code.data(),code.size_bytes())==0 && (!live_read ||
           std::memcmp(reinterpret_cast<const void*>(address),code.data(),code.size_bytes())==0);
}
bool RetailSafeSpecialization(const Shader::Info& info) {
    for(const auto& r:info.buffers)
        if(r.GetSharp(info).num_format==u32(AmdGpu::NumberFormat::SnormNz)) return false;
    for(const auto& r:info.images)
        if(r.GetSharp(info).num_format==u32(AmdGpu::NumberFormat::SnormNz)) return false;
    for(const auto& r:info.fmasks)
        if(r.GetSharp(info).num_format==u32(AmdGpu::NumberFormat::SnormNz)) return false;
    return true;
}
bool RetailPrepTitle() {
    return BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial());
}
}
void PipelineCache::RememberRetailStage(const Shader::ShaderParams& params,
        const Shader::Info& info,const Shader::StageSpecialization& live,
        const Shader::StageSpecialization& stored,vk::ShaderModule module,size_t perm) {
    if(!retail_preparation || !module || !info.sharp_tables.empty() ||
        (info.sw_stage!=SwStage::Vertex && info.sw_stage!=SwStage::Fragment) ||
        info.srt_info.flattened_bufsize_dw>4096) return;
    auto& prep=*retail_preparation;
    std::scoped_lock lock{prep.mutex};
    const auto it=prep.known.find(params.Base());
    if(it!=prep.known.end()) {
        for(const auto& old:*it->second) {
            if(old->module==module && old->permutation==perm &&
               old->info.pgm_hash==params.hash && old->live_runtime==live.runtime_info &&
               old->live_start==live.start && old->fetch_code==live.fetch_shader_data.captured_code)
                return;
        }
    }
    auto k=std::make_shared<RetailPreparation::Known>(info,live,stored,module,perm);
    k->info.user_data={};k->info.params.reset();k->info.pgm_base=params.Base();
    k->info.flattened_ud_buf.clear();k->info.srt_guest_sources.clear();
    if(info.has_fetch_shader) {
        if(k->fetch_code.empty() || k->fetch_code.size()>1024) return;
    }
    // Readers keep their immutable list while the CP publishes a new version.
    auto next=std::make_shared<RetailPreparation::Variants>();
    next->push_back(std::move(k));
    if(it!=prep.known.end()) {
        prep.variant_count-=it->second->size();
        for(const auto& old:*it->second) {
            if(next->size()==16) break;
            if(old->info.pgm_hash==params.hash && old->info.hw_stage==info.hw_stage &&
               old->info.sw_stage==info.sw_stage) next->push_back(old);
        }
    }
    if(prep.variant_count+next->size()>4096) {
        prep.known.clear();
        prep.variant_count=0;
    }
    prep.variant_count+=next->size();
    prep.known[params.Base()]=std::move(next);
}
struct PipelineCache::RetailScratch {
    struct Entry {
        std::shared_ptr<const RetailPreparation::Known> owner;
        std::unique_ptr<Shader::Info> info;
    };
    Entry vs, ps;
};
std::shared_ptr<PipelineCache::PreparationBatch> PipelineCache::PrepareRetailSubmission(
        std::span<const u32> words,const AmdGpu::Regs& regs) {
    if(!RetailPrepTitle() || EmulatorSettings.IsShaderCollect() || words.size()<32 || words.size()>262144) return {};
    if(!retail_preparation) {
        retail_preparation=std::make_unique<RetailPreparation>();
        LOG_INFO(Render_Vulkan,"BACHATA_RETAIL_PREPARATION workers={} scanner=1 safe_backing=true",retail_preparation->worker_count);
    }
    auto batch=std::make_shared<PreparationBatch>();
    batch->words.assign(words.begin(),words.end());
    auto baseline=std::make_shared<AmdGpu::Regs>(regs);
    auto* prep=retail_preparation.get();
    if(!prep->scanner.TrySubmit([this,prep,batch,baseline] {
        try {
            auto state=baseline;
            size_t first=0,pos=0,draws=0;
            u64 checksum=0, prefix=0;
            auto submit=[&](size_t end) {
                if(!draws || end<=first || batch->consumed.load(std::memory_order_acquire)>=end) return;
                auto begin_state=std::move(state);
                prep->workers.TrySubmit([this,prep,batch,begin_state,first,end,prefix] {
                    try {
                        // Private to one checkpoint. Retain the immutable owner so
                        // replacing a permutation cannot alias a recycled address.
                        RetailScratch scratch;
                        auto& r=*begin_state;
                        u64 replay=prefix;
                        for(size_t p=first;p<end;) {
                            if(batch->consumed.load(std::memory_order_acquire)>=end) break;
                            auto packet=AmdGpu::ReadPm4Packet(std::span<const u32>(batch->words).subspan(p,end-p));
                            if(packet.empty() || !AmdGpu::ApplyGraphicsRegisterPacket<true>(r,packet,replay)) break;
                            const auto* h=reinterpret_cast<const AmdGpu::PM4Header*>(packet.data());
                            using Op=AmdGpu::PM4ItOpcode;
                            const bool direct=h->type==3 && (h->type3.opcode==Op::DrawIndex2 ||
                                h->type3.opcode==Op::DrawIndexOffset2 || h->type3.opcode==Op::DrawIndexAuto);
                            if(direct && p>=batch->consumed.load(std::memory_order_acquire) &&
                                r.stage_enable.raw==AmdGpu::ShaderStageEnable::VgtStages::Vs) {
                                auto draw=std::make_shared<PreparedDraw>();
                                draw->checksum=replay;
                                draw->complete=BuildRetailKey(*draw,r,scratch);
                                if(std::ranges::any_of(draw->stages,[](const auto& s){return bool(s.known);})) {
                                    std::scoped_lock lk{batch->mutex};
                                    if(p>=batch->consumed.load(std::memory_order_acquire) && batch->ready.size()<256)
                                        batch->ready.emplace(p,std::move(draw));
                                }
                            }
                            p+=packet.size();
                        }
                    } catch(...) {}
                });
            };
            auto scan=std::make_unique<AmdGpu::Regs>(*baseline);
            for(;pos<batch->words.size();) {
                if(batch->consumed.load(std::memory_order_acquire)>=batch->words.size()) break;
                const auto packet=AmdGpu::ReadPm4Packet(std::span<const u32>(batch->words).subspan(pos));
                if(packet.empty()) break;
                const auto* h=reinterpret_cast<const AmdGpu::PM4Header*>(packet.data());
                using Op=AmdGpu::PM4ItOpcode;
                if(h->type==3 && h->type3.opcode==Op::IndirectBuffer) break;
                if(!AmdGpu::ApplyGraphicsRegisterPacket<true>(*scan,packet,checksum)) break;
                if(h->type==3 && (h->type3.opcode==Op::DrawIndex2 || h->type3.opcode==Op::DrawIndexOffset2 ||
                    h->type3.opcode==Op::DrawIndexAuto)) ++draws;
                pos+=packet.size();
                if(draws>=24) {submit(pos);
                    if(pos<batch->words.size()) state=std::make_shared<AmdGpu::Regs>(*scan);
                    first=pos;draws=0;prefix=checksum;}
            }
            submit(pos);
        } catch(...) {}
    })) return {};
    return batch;
}
void PipelineCache::ActivateRetailDraw(const std::shared_ptr<PreparationBatch>& batch,size_t offset,u64 checksum) {
    active_retail_draw.reset();
    if(!batch) return;
    batch->consumed.store(offset+1,std::memory_order_release);
    std::scoped_lock lk{batch->mutex};
    // Workers may complete out of order. Only visit the consumed prefix,
    // leaving future packets untouched while the producer lock is held.
    while(!batch->ready.empty()) {
        auto it=batch->ready.begin();
        if(it->first>offset) break;
        if(it->first==offset && it->second->checksum==checksum) active_retail_draw=std::move(it->second);
        batch->ready.erase(it);
    }
}
void PipelineCache::ClearRetailDraw() {
    validated_pipeline=nullptr;
    active_retail_draw.reset();
}
std::shared_ptr<const RetailInputs> PipelineCache::ValidatedInputs(
        const Pipeline* pipeline,std::span<const AmdGpu::Buffer> data,u32 step0,u32 step1) const {
    if(!pipeline || validated_pipeline!=pipeline || !active_retail_draw) return {};
    const auto& inputs=active_retail_draw->inputs;
    if(!inputs || !inputs->Matches(data,step0,step1)) return {};
    const auto& known=active_retail_draw->stages[u32(SwStage::Vertex)].known;
    const auto& fetch=validated_pipeline->GetFetchShader();
    if(!known || (fetch.Empty() && !data.empty()) ||
       fetch!=known->spec.fetch_shader_data) return {};
    ++retail_preparation->input_reuses;
    retail_preparation->merged_ranges+=inputs->ranges.size();
    return inputs;
}
void PipelineCache::FinishRetailSubmission(const std::shared_ptr<PreparationBatch>& batch) {
    if(!batch) return;
    batch->consumed.store(batch->words.size(),std::memory_order_release);
    std::scoped_lock lk{batch->mutex};
    batch->ready.clear();
}
bool PipelineCache::TryRetailStage(const Shader::ShaderParams& params,const Shader::Info& info,
        const Shader::RuntimeInfo& runtime,const Shader::Backend::Bindings& start,
        const Program::Module& module,size_t perm) {
    if(!active_retail_draw || !retail_preparation ||
       (info.sw_stage!=SwStage::Vertex && info.sw_stage!=SwStage::Fragment)) return false;
    const auto& stage=active_retail_draw->stages[u32(info.sw_stage)];
    auto& prep=*retail_preparation;
    ++prep.attempts;
    const bool match=[&] {
        if(!stage.known || !module.module || module.module!=stage.known->module ||
           stage.known->permutation!=perm || stage.known->info.pgm_hash!=params.hash ||
           stage.known->info.pgm_base!=params.Base() ||
           stage.known->info.hw_stage!=info.hw_stage || stage.known->info.sw_stage!=info.sw_stage ||
           stage.known->live_runtime!=runtime || stage.known->live_start!=start ||
           stage.flat!=info.flattened_ud_buf ||
           stage.generation!=Core::Memory::Instance()->MappingGeneration() ||
           !RetailFetchMatches(info,stage.known->fetch_code,true)) return false;
        const auto& attrs=stage.known->spec.fetch_shader_data.attributes;
        if(attrs.size()!=stage.vertices.size()) return false;
        for(size_t i=0;i<attrs.size();++i)
            if(!(attrs[i].GetSharp(info)==stage.vertices[i])) return false;
        return stage.generation==Core::Memory::Instance()->MappingGeneration();
    }();
    if(match) ++prep.accepted;else ++prep.rejected;
    if(prep.attempts%16384==0) LOG_INFO(Render_Vulkan,
        "BACHATA_RETAIL_PREPARATION attempts={} accepted={} rejected={}",
        prep.attempts,prep.accepted,prep.rejected);
    return match;
}

// Same render target, blending, sample and runtime rules as the live path.
// Workers own their register file and never touch live program or PSO maps.
bool PipelineCache::BuildRetailKey(PreparedDraw& draw, const AmdGpu::Regs& regs, RetailScratch& state) {
    if(regs.stage_enable.raw!=AmdGpu::ShaderStageEnable::VgtStages::Vs ||
       regs.num_interp>std::size(regs.ps_inputs)) return false;
    const auto& vs=draw.stages[u32(SwStage::Vertex)];
    const auto& fs=draw.stages[u32(SwStage::Fragment)];
    auto& prep=*retail_preparation;
    auto& key=draw.key;
    return BuildGraphicsKey(key,regs,instance,[&] {
        Shader::Backend::Bindings bindings{};
        for(auto hw:{HwStage::Fragment,HwStage::Vertex}) {
            const auto sw=hw==HwStage::Fragment?SwStage::Fragment:SwStage::Vertex;
            if(!regs.stage_enable.IsStageEnabled(u32(hw))) continue;
            const auto* pgm=regs.ProgramForStage(u32(hw));
            if(!pgm || !pgm->Address<u32*>()) continue;
            const auto base=pgm->Address<VAddr>();
            std::shared_ptr<const RetailPreparation::Variants> variants;
            {
                std::scoped_lock lk{prep.mutex};
                auto it=prep.known.find(base);
                if(it!=prep.known.end()) variants=it->second;
            }
            if(!variants) continue;
            Shader::RuntimeInfo runtime{};
            DescribeStage(hw,sw,runtime,regs,key,{});
            auto& scratch=hw==HwStage::Fragment?state.ps:state.vs;
            for(auto k:*variants) {
                if(k->info.hw_stage!=hw || k->info.sw_stage!=sw ||
                   k->live_runtime!=runtime || k->live_start!=bindings) continue;
                if(scratch.owner!=k) {
                    scratch.info=std::make_unique<Shader::Info>(k->info);
                    scratch.owner=k;
                }
                auto& info=*scratch.info;
                // A failed speculative walker can leave partial words.
                info.flattened_ud_buf.clear();
                info.pgm_base=base;info.user_data=pgm->user_data;
                auto* mem=Core::Memory::Instance();
                const u64 gen=mem->MappingGeneration();
                if(gen&1) continue;
                Shader::SpeculativeSrtScope safe;
                info.RefreshFlatBuf();
                if(safe.Failed() || !RetailFetchMatches(info,k->fetch_code) || !RetailSafeSpecialization(info)) continue;
                std::vector<AmdGpu::Buffer> vertex;
                bool ok=true;
                for(const auto& attr:k->spec.fetch_shader_data.attributes) {
                    AmdGpu::Buffer b{};
                    if(!RetailReadVertex(info,attr,b)) {ok=false;break;}
                    vertex.push_back(b);
                }
                if(!ok) continue;
                const Shader::StageSpecialization spec(info,k->live_runtime,
                    profile,k->live_start,&k->spec.fetch_shader_data,vertex);
                if(!k->spec.Matches(spec,true) || gen!=mem->MappingGeneration()) continue;
                if(safe.Failed()) continue;
                info.AddBindings(bindings);
                draw.stages[u32(sw)]={std::move(k),std::move(info.flattened_ud_buf),std::move(vertex),gen};
                break;
            }
        }
        const auto* ps=regs.ProgramForStage(u32(HwStage::Fragment));
        const bool has_ps=regs.stage_enable.IsStageEnabled(u32(HwStage::Fragment)) &&
                          ps && ps->Address<VAddr>();
        if(!vs.known || has_ps!=bool(fs.known)) return false;
        for(const auto* stage:{&fs,&vs}) {
            if(!stage->known) continue;
            const auto& k=*stage->known;
            key.stage_hashes[u32(k.info.sw_stage)]=HashCombine(k.info.pgm_hash,k.permutation);
        }
        key.mrt_mask=fs.known?fs.known->info.mrt_mask:0u;
        key.num_color_attachments=std::bit_width(key.mrt_mask);
        if(key.num_color_attachments>AmdGpu::NUM_COLOR_BUFFERS) return false;
        auto inputs=std::make_shared<RetailInputs>();
        if(!inputs->Build(vs.known->spec.fetch_shader_data,vs.vertices,
                          regs.vgt_instance_step_rate_0,regs.vgt_instance_step_rate_1)) return false;
        if(!instance.IsVertexInputDynamicState()) {
            for(size_t i=0;i<vs.vertices.size();++i) {
                const auto& b=vs.vertices[i];
                if(!b) return false;
                key.vertex_buffer_formats[i]=inputs->attributes[i].format;
            }
        }
        // Use the already flattened worker snapshot. The CP validates the same
        // bytes and the memory generation before handing them to the recorder.
        auto decode=[](auto& info,auto& stage,auto& sharps) {
            info.flattened_ud_buf.swap(stage.flat);
            sharps.Prepare(info);
            info.flattened_ud_buf.swap(stage.flat);
        };
        decode(*state.vs.info,draw.stages[u32(SwStage::Vertex)],inputs->vs);
        if(fs.known) decode(*state.ps.info,draw.stages[u32(SwStage::Fragment)],inputs->ps);
        draw.inputs=std::move(inputs);
        return true;
    });
}

// Only the command processor can publish a cache hit. Re-read live FEX
// resources under the current writer ticket, even on a matching PM4 checksum.
const GraphicsPipeline* PipelineCache::TryRetailPipeline() {
    const auto& draw=*active_retail_draw;
    if(!draw.complete) return nullptr;
    const auto& regs=liverpool->DrawRegs();
    if(regs.stage_enable.raw!=AmdGpu::ShaderStageEnable::VgtStages::Vs) return nullptr;
    const auto it=graphics_pipelines.find(draw.key);
    if(it==graphics_pipelines.end() || !it->second) return nullptr;
    const auto* pipeline=it->second.get();
    const auto generation=Core::Memory::Instance()->MappingGeneration();
    if(generation&1) return nullptr;
    for(auto sw:{SwStage::Fragment,SwStage::Vertex}) {
        const auto& stage=draw.stages[u32(sw)];
        if(!stage.known) {
            if(sw!=SwStage::Fragment || pipeline->GetStages()[u32(sw)]) return nullptr;
            const auto* ps=regs.ProgramForStage(u32(HwStage::Fragment));
            if(regs.stage_enable.IsStageEnabled(u32(HwStage::Fragment)) &&
               ps && ps->Address<VAddr>()) return nullptr;
            continue;
        }
        const auto& k=*stage.known;
        if(stage.generation!=generation || !regs.stage_enable.IsStageEnabled(u32(k.info.hw_stage)))
            return nullptr;
        const auto* pgm=regs.ProgramForStage(u32(k.info.hw_stage));
        if(!pgm || pgm->Address<VAddr>()!=k.info.pgm_base) return nullptr;
        const auto params=AmdGpu::GetParams(*pgm);
        if(params.hash!=k.info.pgm_hash || params.Base()!=k.info.pgm_base) return nullptr;
        auto live=program_cache.find(params.hash);
        if(live==program_cache.end() || !live.value()) return nullptr;
        auto& program=*live.value();
        if(k.permutation>=program.modules.size() || program.last_used!=k.permutation) return nullptr;
        const auto& candidate=program.modules[k.permutation];
        if(!candidate.effective_info || candidate.module!=k.module ||
           pipeline->GetStages()[u32(sw)]!=candidate.effective_info.get()) return nullptr;
        auto& info=*candidate.effective_info;
        info.pgm_base=params.Base();
        info.user_data=params.user_data;
        info.RefreshFlatBuf();
        if(srt_sync) srt_sync(info);
        if(!TryRetailStage(params,info,k.live_runtime,k.live_start,candidate,k.permutation))
            return nullptr;
    }
    return generation==Core::Memory::Instance()->MappingGeneration()?pipeline:nullptr;
}
