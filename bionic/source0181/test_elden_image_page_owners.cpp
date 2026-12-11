// SPDX-License-Identifier: GPL-2.0-or-later
#include "video_core/texture_cache/image_page_owners.h"
#include <array>
#include <random>
#include <iostream>
#include <cstdlib>
#include <cassert>
int main() {
    using Owners=VideoCore::ImagePageOwners;
    using W=Owners::Word;
    constexpr unsigned N=512, P=64;
    constexpr W base=0x100000;
    Owners ledger;
    std::array<Owners::Range,N> expected{};
    std::array<int,P> watches{};
    unsigned transitions=0;
    const auto protect=[&](W at,W size,bool track){
        assert(at>=base && at+size<=base+P*Owners::Page);
        assert(size && size%Owners::Page==0);
        ++transitions;
        for (W i=(at-base)/Owners::Page; i<(at+size-base)/Owners::Page; ++i) {
            assert(watches[i]==(track?0:1)); watches[i]=track?1:0;
        }
    };
    auto set=[&](unsigned i,W a,W b){
        ledger.Sync(i+1,a,b,protect);
        expected[i]={a,b};
    };
    const auto verify=[&]{
        for(unsigned p=0;p<P;++p){
            W n=0,lo=base+p*Owners::Page,hi=lo+Owners::Page;
            for(const auto r:expected) if(r && r.begin<hi && lo<r.end) ++n;
            assert(ledger.Count(lo)==n && watches[p]==(n!=0));
        }
    };
    for(unsigned i=0;i<N;++i) set(i,base+9,base+15);
    assert(ledger.Count(base)==N && transitions==1);
    verify();
    set(0,base+1,base+300); assert(transitions==1);
    for(unsigned i=0;i<N;++i) set(i,0,0);
    assert(transitions==2 && ledger.RunCount()==1);
    std::mt19937 rng(0x260409);
    for(unsigned t=0;t<20000;++t){
        unsigned i=rng()%N;
        if(rng()%3==0) set(i,0,0);
        else {
            W a=base+(rng()%(P*Owners::Page-1));
            W b=a+1+rng()%(base+P*Owners::Page-a);
            set(i,a,b);
        }
        verify();
    }
    for(unsigned i=0;i<N;++i) set(i,0,0);
    verify(); assert(ledger.RunCount()==1);
    std::cout<<"BACHATA_ELDEN_IMAGE_PAGE_OWNERS_PASS 20000 differential transitions, 512 overlapping owners\n";
}
