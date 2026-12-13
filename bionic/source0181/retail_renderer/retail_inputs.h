// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <algorithm>
#include <cstring>
#include <memory>
#include <span>
#include <vector>
#include "video_core/renderer_vulkan/vk_graphics_pipeline.h"
#include "video_core/renderer_vulkan/liverpool_to_vk.h"

namespace Vulkan {
// Only owned data. Mapping, hazards and Vulkan calls stay on the recorder.
struct RetailInputs {
    using Sharps = decltype(Shader::Info::order_sharps);
    Sharps vs, ps;
    struct Range { u64 base, end; };
    std::vector<Range> ranges;
    std::vector<u32> range_index;
    std::vector<vk::VertexInputAttributeDescription2EXT> attributes;
    std::vector<vk::VertexInputBindingDescription2EXT> bindings;
    std::vector<AmdGpu::Buffer> vertices;
    u32 rate0{}, rate1{};

    bool MakeRanges() {
        ranges.clear();
        range_index.clear();
        for (const auto& b : vertices) {
            const u64 base=b.base_address, size=b.GetSize();
            if (!base || !size) continue;
            if (size>UINT64_MAX-base) return false;
            ranges.push_back({base,base+size});
        }
        std::ranges::sort(ranges,{},&Range::base);
        size_t n=0;
        for (const auto r : ranges) {
            if (!n || ranges[n-1].end<r.base) ranges[n++]=r;
            else ranges[n-1].end=std::max(ranges[n-1].end,r.end);
        }
        ranges.resize(n);
        for (const auto& b : vertices) {
            if (!b.base_address || !b.GetSize()) {
                range_index.push_back(UINT32_MAX);
                continue;
            }
            auto it=std::ranges::find_if(ranges,[&](const auto& r){
                return b.base_address>=r.base && b.base_address<r.end;
            });
            if (it==ranges.end()) return false;
            range_index.push_back(static_cast<u32>(it-ranges.begin()));
        }
        return true;
    }

    bool Build(const Shader::Gcn::FetchShaderData& fetch, std::span<const AmdGpu::Buffer> data,
               u32 step0,u32 step1) {
        using Rate=Shader::Gcn::VertexAttribute::InstanceIdType;
        if(data.size()!=fetch.attributes.size() || data.size()>MaxVertexBufferCount) return false;
        rate0=step0; rate1=step1;
        vertices.assign(data.begin(),data.end());
        attributes.clear(); bindings.clear();
        attributes.reserve(data.size()); bindings.reserve(data.size());
        for(u32 i=0;i<data.size();++i) {
            const auto& b=data[i];
            const auto format=LiverpoolToVK::TrySurfaceFormat(b.GetDataFmt(),b.GetNumberFmt());
            if(format==vk::Format::eUndefined && b.GetDataFmt()!=AmdGpu::DataFormat::FormatInvalid)
                return false;
            const auto rate=fetch.attributes[i].GetStepRate();
            attributes.push_back({.location=i,.binding=i,.format=format,.offset=0});
            bindings.push_back({.binding=i,.stride=b.GetStride(),
                .inputRate=rate==Rate::None?vk::VertexInputRate::eVertex:vk::VertexInputRate::eInstance,
                .divisor=rate==Rate::OverStepRate0?step0:(rate==Rate::OverStepRate1?step1:1u)});
        }
        return MakeRanges();
    }

    bool Matches(std::span<const AmdGpu::Buffer> data,u32 a,u32 b) const {
        return a==rate0 && b==rate1 && data.size()==vertices.size() &&
               (data.empty() || !std::memcmp(vertices.data(),data.data(),data.size_bytes()));
    }

    template<class Snapshots>
    static void Attach(const std::shared_ptr<const RetailInputs>& owner, Snapshots& snapshot) {
        for(auto sw:{Shader::SwStage::Vertex,Shader::SwStage::Fragment}) {
            const auto index=u32(sw);
            if(!snapshot.pointers[index]) continue;
            auto& stage=snapshot.storage->values[index];
            const auto& resources=sw==Shader::SwStage::Vertex?owner->vs:owner->ps;
            stage.order_sharps.Adopt(std::shared_ptr<const Sharps>(owner,&resources));
        }
    }
};
}
