// SPDX-FileCopyrightText: Copyright 2026 Bachata S4+ contributors
// SPDX-License-Identifier: GPL-2.0-or-later
// Test actual Android SAF broker translation without Android or real content.
// Simulates BSF1 STAT/LIST/OPEN for an on-disk 64-byte fake Phyre resource.
#include "android_saf_bridge.h"
#include "android_saf_transport.h"
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <filesystem>
#include <fcntl.h>
#include <string>
#include <string_view>
#include <unistd.h>
#include <vector>

namespace {
std::string g_local_file;
std::string g_last_open;
unsigned g_requests{}, g_lists{};
bool g_fail_next_list{}, g_deny_recovered{}, g_have_recovered{};
void Be32(std::vector<std::uint8_t>& x, unsigned n) {
    for (int s=24;s>=0;s-=8) x.push_back((n>>s)&255u);
}
void Be64(std::vector<std::uint8_t>& x, std::uint64_t n) {
    for (int s=56;s>=0;s-=8) x.push_back((n>>s)&255u);
}
bool Directory(std::string_view path) {
    return path.empty()||path=="sce_sys"||path=="gra"||path=="gra/shader";
}
bool File(std::string_view path) {
    return path=="sce_sys/param.sfo" || path=="gra/shader/shader.GNM.phyre" ||
           (g_have_recovered && path=="gra/shader/recovered.rpk");
}
std::vector<std::uint8_t> BuildResponseList(std::string_view path) {
    std::string leaf;
    bool dir=false;
    if(path.empty()){leaf="gra";dir=true;}
    else if(path=="gra"){leaf="shader";dir=true;}
    else if(path=="gra/shader"){leaf="shader.GNM.phyre";dir=false;}
    else if(path=="sce_sys"){leaf="param.sfo";dir=false;}
    else return {0,0,0,0};
    std::vector<std::uint8_t> out;
    Be32(out,1);
    out.push_back(0);
    out.push_back(static_cast<std::uint8_t>(leaf.size()));
    for(char c:leaf)out.push_back(c);
    out.push_back(dir?1:0);
    Be64(out,dir?0:64);
    Be64(out,0);
    return out;
}
} // namespace

namespace BachataSaf::Protocol {
std::uint16_t Read16(const std::uint8_t* p) {
    return (std::uint16_t(p[0])<<8)|p[1];
}
std::uint32_t Read32(const std::uint8_t* p) {
    return (std::uint32_t(p[0])<<24)|(std::uint32_t(p[1])<<16)|
           (std::uint32_t(p[2])<<8)|p[3];
}
std::uint64_t Read64(const std::uint8_t* p) {
    return (std::uint64_t(Read32(p))<<32)|Read32(p+4);
}
Reply Request(const std::string&,const std::string&,int opcode,std::string_view path) {
    ++g_requests;
    Reply ret;
    if(opcode==1 && (Directory(path)||File(path))){
        ret.status=0;
        ret.bytes.push_back(Directory(path)?1:0);
        Be64(ret.bytes,File(path)?64:0);
        Be64(ret.bytes,0);
    } else if(opcode==2){
        ++g_lists;
        if (g_fail_next_list) {
            g_fail_next_list = false;
            return ret; // a failed query may not become a negative cache entry
        }
        ret.status=0;ret.bytes=BuildResponseList(path);
    } else if(opcode==3 && File(path)){
        ret.fd=::open(g_local_file.c_str(),O_RDONLY|O_CLOEXEC);
        if(ret.fd>=0){ret.status=0;g_last_open=path;}
    } else {
        ret.status = g_deny_recovered && path=="gra/shader/recovered.rpk" ? 3 : 1;
    }
    return ret;
}
} // namespace BachataSaf::Protocol

int main(int argc,char** argv) {
    assert(argc==3);
    g_local_file=argv[1];
    const std::filesystem::path scratch(argv[2]);
    assert(BachataSaf::Configure("test-socket","test-token",scratch,scratch));
    BachataSaf::RegisterGuestAlias("/app0","PhyreFIOS2");
    assert(BachataSaf::StatPath("PhyreFIOS2/gra/shader/shader.GNM.phyre"));
    // Real DocumentsProvider case often differs from game's import.
    assert(BachataSaf::StatPath("PhyreFIOS2/GRA/SHADER/SHADER.gnm.phyre"));
    auto fd=BachataSaf::OpenFd("PhyreFIOS2/gra/shader/shader.GNM.phyre");
    assert(fd && *fd>=0);
    assert(g_last_open=="gra/shader/shader.GNM.phyre");
    std::array<char,8> bytes{};
    assert(::pread(*fd,bytes.data(),bytes.size(),0)==8);
    assert(std::string_view(bytes.data(),4)=="TEST");
    ::close(*fd);
    auto fd2=BachataSaf::OpenFd("PhyreFIOS2/GRA/SHADER/shader.gnm.phyre");
    assert(fd2 && *fd2>=0);
    assert(g_last_open=="gra/shader/shader.GNM.phyre");
    ::close(*fd2);
    std::vector<BachataSaf::Entry> files;
    assert(BachataSaf::List("PhyreFIOS2/gra/shader",files));
    assert(files.size()==1&&files[0].name=="shader.GNM.phyre");
    auto host=BachataSaf::Resolve("PhyreFIOS2/gra/shader/shader.GNM.phyre");
    assert(host && std::filesystem::exists(*host));

    const auto asset="/app0/gra/shader/shader.GNM.phyre";
    BachataSaf::SetAssetReuse(true);
    auto a=BachataSaf::OpenFd(asset,true);
    const auto requests=g_requests;
    bool dir=true;
    assert(BachataSaf::StatPath(asset,&dir) && !dir);
    auto b=BachataSaf::OpenFd(asset,true);
    assert(a && b && *a!=*b && requests==g_requests);
    ::close(*a);
    BachataSaf::SetAssetReuse(false);
    assert(::pread(*b,bytes.data(),4,0)==4 && std::string_view(bytes.data(),4)=="TEST");
    ::close(*b);
    auto c=BachataSaf::OpenFd(asset,true);
    assert(c && g_requests>requests);
    ::close(*c);

    const auto undefined = "/app0/gra/shader/absent.rpk";
    assert(!BachataSaf::StatPath(undefined));
    const auto unconfigured_requests = g_requests;
    assert(!BachataSaf::StatPath(undefined) && g_requests > unconfigured_requests);
    BachataSaf::SetDirectorySnapshots(true);
    g_fail_next_list = true;
    assert(!BachataSaf::StatPath(undefined));
    const auto after_failed_list = g_requests;
    assert(!BachataSaf::StatPath(undefined) && g_requests > after_failed_list);
    const auto after_absent = g_requests;
    assert(!BachataSaf::StatPath(undefined) && !BachataSaf::OpenFd(undefined));
    assert(g_requests == after_absent);
    const auto after_lists = g_lists;
    assert(!BachataSaf::OpenFd("/hostapp/gra/shader/another.rpk"));
    assert(g_lists == after_lists); // reuse all three validated directory snapshots
    auto case_fd = BachataSaf::OpenFd("/app0/GRA/SHADER/shader.gnm.phyre");
    assert(case_fd && g_lists == after_lists && g_last_open == "gra/shader/shader.GNM.phyre");
    ::close(*case_fd);
    g_deny_recovered = true;
    const auto restored = "/app0/gra/shader/recovered.rpk";
    assert(!BachataSaf::StatPath(restored));
    g_have_recovered = true;
    auto recovered = BachataSaf::OpenFd(restored);
    assert(recovered && *recovered >= 0); // access denial cannot be cached as absence
    ::close(*recovered);
    assert(BachataSaf::Configure("test-socket","test-token",scratch,scratch));
    BachataSaf::SetDirectorySnapshots(true);
    const auto after_reset = g_requests;
    assert(!BachataSaf::StatPath(undefined) && g_requests > after_reset);
    BachataSaf::Shutdown();
    std::puts("BACHATA_RELEASE026_FIOS_ALIAS_SAF_STAT_LIST_OPEN_PASS");
}
