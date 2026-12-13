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
int main(){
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
                cp.LoadAndStartModule("/app0/libtbb.prx",0,nullptr,&result);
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
        subprocess.run(['c++','-std=c++23','-O1','-DFIOS_TEST_FEX=1','-fsanitize=undefined',
                        '-fno-sanitize-recover=all','-I',str(src),'-x','c++','-','-o',str(exe)],
                       input=cpp,text=True,check=True)
        subprocess.run([str(exe)],check=True)
    print("Linked retail boot: 20 module selection, TLS and start-order cases passed")


if __name__=='__main__':
    import sys
    check_linked(Path(sys.argv[1]))
