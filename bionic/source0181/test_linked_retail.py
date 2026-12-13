"""Exercise post-overlay relocation and initializer ordering with synthetic PRX exports."""
from pathlib import Path
import subprocess
import tempfile
from test_shared_io_fios_exports import program


def check_linked(src):
    cpp = program(src.parent)
    cpp = cpp[:cpp.index("int main(")]
    cpp = cpp.replace('    std::unique_ptr<Module> next_module;', '''
    std::vector<std::string> started;
    std::string missing;
    std::unique_ptr<Module> next_module;''').replace('        if(!next_module)return -1;', '''
        if(path==missing)return -1;
        next_module=std::make_unique<Module>();
        next_module->start=[this,path](){started.push_back(path.filename().string());return 0;};
        next_module->tls.image_size=8;''')
    cpp += r"""
#include "core/libraries/sysmodule/retail_boot.h"
#include <latch>
#include <thread>
void CheckDriveStates(){
    BachataBoot::DriveModules mods;
    assert(!mods.Active());
    mods.Pin("/app0/libtbb.prx",3);
    mods.Pin("/app0/oskGNMm.prx",7,true);
    assert(mods.Active());
    auto unused=[](auto...){assert(false);return -1;};
    int result=19;
    auto load=[&](const char* name){return mods.Load(name,0,nullptr,0,nullptr,&result,unused);};
    assert(load(nullptr)==ORBIS_KERNEL_ERROR_EFAULT);
    assert(load("missing")==ORBIS_KERNEL_ERROR_ENOENT);
    assert(load("libtbb.prx")==ORBIS_KERNEL_ERROR_EBUSY);
    mods.CompleteBoot(3,-9);
    assert(load("libtbb.prx")==ORBIS_KERNEL_ERROR_ESTART && result==-9);
    assert(mods.Stop(7,0,nullptr,0,nullptr)==ORBIS_KERNEL_ERROR_EBUSY);
    assert(mods.Stop(8,0,nullptr,0,nullptr)==ORBIS_KERNEL_ERROR_ESRCH);
    assert(mods.Stop(7,1,nullptr,0,nullptr)==ORBIS_KERNEL_ERROR_EINVAL);
    const auto file="oskGNMm.prx";
    assert(mods.Load(file,1,nullptr,0,nullptr,&result,unused)==ORBIS_KERNEL_ERROR_EINVAL);
    std::latch entered{1},release{1};
    int argument=73;
    std::thread worker([&]{
        int out=0;
        auto init=[&](auto path,auto bytes,auto data,int* ret){
            assert(path=="/app0/oskGNMm.prx" && bytes==sizeof(argument) && data==&argument);
            assert(load(file)==ORBIS_KERNEL_ERROR_EBUSY && result==-9);
            entered.count_down();
            release.wait();
            *ret=-37;
            return 7;
        };
        assert(mods.Load(file,sizeof(argument),&argument,0,nullptr,&out,init)==ORBIS_KERNEL_ERROR_ESTART);
        assert(out==-37);
    });
    entered.wait();
    assert(load("/app0/oskGNMm.prx")==ORBIS_KERNEL_ERROR_EBUSY && result==-9);
    release.count_down();
    worker.join();
    assert(load(file)==ORBIS_KERNEL_ERROR_ESTART && result==-37);
}
int main(){
    CheckDriveStates();
    for (std::string_view title:{"CUSA00093","CUSA18723","CUSA02299","CUSA00552","OTHER"}) {
        for (int option=0;option<4;++option) {
            Core::Linker cp;
            cp.m_modules.emplace_back(std::make_unique<Core::Module>());
            cp.m_donor_mspace_active=cp.m_donor_mspace_pending=BachataBoot::LinkedBoot(title);
            BachataBoot::ApplicationModules modules;
            std::array<unsigned,4> order{1,2,3,4};
            if (option==1) cp.missing="/app0/logiWheel.prx";
            if (option==2) cp.missing="/app0/sce_module/libc.prx";
            const bool hle=option==3;
            const auto fios="/app0/sce_module/libSceFios2.prx";
            modules.Link(cp,title,fios,hle,order,[](auto,auto){});
            assert(cp.started.empty());
            if(title=="OTHER"){assert(cp.load_paths.empty());continue;}
            assert(cp.m_donor_boot_selected);
            assert(cp.m_donor_native_libc==(option!=2));
            assert(order[2]==(option==2?3:4));
            int result{};
            for(auto index:order){
                if(index==4&&option!=2)cp.LoadAndStartModule("/app0/sce_module/libc.prx",0,nullptr,&result);
                if(index==3&&!hle)cp.LoadAndStartModule(fios,0,nullptr,&result);
            }
            modules.Start(cp,[](auto,int h,int r){assert(h>0&&r==0);});
            std::vector<std::string> expected;
            if(option!=2)expected.push_back("libc.prx");
            if(!hle)expected.push_back("libSceFios2.prx");
            if(option!=2&&title=="CUSA00093"){
                expected.insert(expected.end(),{"libtbb.prx","libfmod.prx","libfmodstudio.prx","iksemelGNMm.prx"});
                if(option!=1)expected.push_back("logiWheel.prx");
                auto start=[&](std::string_view path,u64 bytes,const void* data,int* out){
                    return cp.LoadAndStartModule(std::filesystem::path(path),bytes,data,out);
                };
                auto& pinned=cp.drive_modules;
                assert(cp.started==expected);
                assert(pinned.Load("libtbb.prx",0,nullptr,0,nullptr,&result,start)==int(cp.FindByName("/app0/libtbb.prx")));
                int arg=1;
                int h=pinned.Load("oskGNMm.prx",sizeof(arg),&arg,0,nullptr,&result,start);
                assert(h>0 && result==0);
                assert(pinned.Load("/app0/oskGNMm.prx",0,nullptr,0,nullptr,&result,start)==h);
                expected.push_back("oskGNMm.prx");
            }
            if(option!=2&&title=="CUSA18723")expected.push_back("libSceNpCppWebApi.prx");
            assert(cp.started==expected);
            assert(cp.m_prepared_boot_modules.empty()&&cp.generation_changes==expected.size());
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as temp:
        exe=Path(temp)/'boot'
        subprocess.run(['c++','-std=c++23','-O1','-pthread','-DFIOS_TEST_FEX=1','-fsanitize=undefined',
                        '-fno-sanitize-recover=all','-I',str(src),'-x','c++','-','-o',str(exe)],
                       input=cpp,text=True,check=True)
        subprocess.run([str(exe)],check=True,timeout=15)
    print("Linked retail boot: 20 module selection, TLS and start-order cases passed")


if __name__=='__main__':
    import sys
    check_linked(Path(sys.argv[1]))
