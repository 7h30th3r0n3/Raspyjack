#include "wire.hpp"
#include <algorithm>
namespace scout_v2 {
namespace {
constexpr char kAlphabet[]="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
void header(const Frame &f,std::uint8_t *p) {
    p[0]=static_cast<std::uint8_t>(0x20|f.kind);
    for(unsigned i=0;i<4;++i) p[1+i]=static_cast<std::uint8_t>(f.session>>(8*i));
    p[5]=static_cast<std::uint8_t>(f.sequence); p[6]=static_cast<std::uint8_t>(f.sequence>>8); p[7]=f.fragment;
}
void fields(const std::uint8_t *p,Frame &f) {
    f={}; f.kind=p[0]&15;
    for(unsigned i=0;i<4;++i) f.session|=std::uint32_t(p[1+i])<<(8*i);
    f.sequence=static_cast<std::uint16_t>(p[5]|(unsigned(p[6])<<8)); f.fragment=p[7];
}
bool valid(const std::uint8_t *p,std::size_t n) {
    return (p[0]>>4)==2 && (p[0]&15) &&
        crc16(p,n-2)==(p[n-2]|(unsigned(p[n-1])<<8));
}
void checksum(std::uint8_t *p,std::size_t n) {
    auto crc=crc16(p,n-2); p[n-2]=static_cast<std::uint8_t>(crc); p[n-1]=static_cast<std::uint8_t>(crc>>8);
}
int value(std::uint8_t c) {
    if(c>='A' && c<='Z') return c-'A';
    if(c>='a' && c<='z') return c-'a'+26;
    if(c>='0' && c<='9') return c-'0'+52;
    if(c=='-') return 62;
    if(c=='_') return 63;
    return -1;
}
}
std::uint16_t crc16(const std::uint8_t *p,std::size_t n) {
    std::uint16_t crc=0xffff;
    for(std::size_t i=0;i<n;++i) {
        crc^=static_cast<std::uint16_t>(p[i])<<8;
        for(unsigned bit=0;bit<8;++bit) crc=static_cast<std::uint16_t>((crc<<1)^((crc&0x8000)?0x1021:0));
    }
    return crc;
}
bool encode_request(const Frame &f,std::array<std::uint8_t,kRequestBytes> &wire) {
    if(!f.kind || f.kind>15 || !std::all_of(f.payload.begin()+6,f.payload.end(),[](std::uint8_t x){return !x;})) return false;
    std::array<std::uint8_t,16> raw{}; header(f,raw.data()); std::copy_n(f.payload.begin(),6,raw.begin()+8); checksum(raw.data(),raw.size());
    std::uint32_t accumulator=0; unsigned bits=0; std::size_t out=1; wire[0]='~';
    for(auto byte:raw) {
        accumulator=(accumulator<<8)|byte; bits+=8;
        while(bits>=6) { bits-=6; wire[out++]=kAlphabet[(accumulator>>bits)&63]; }
    }
    if(bits) wire[out++]=kAlphabet[(accumulator<<(6-bits))&63];
    wire[out++]='\n'; return out==wire.size();
}
bool decode_request(const std::uint8_t *p,std::size_t n,Frame &f) {
    if(!p || n!=kRequestBytes || p[0]!='~' || p[n-1]!='\n') return false;
    std::array<std::uint8_t,16> raw{}; std::uint32_t accumulator=0; unsigned bits=0; std::size_t out=0;
    for(std::size_t i=1;i<n-1;++i) {
        int digit=value(p[i]); if(digit<0) return false;
        accumulator=(accumulator<<6)|static_cast<unsigned>(digit); bits+=6;
        if(bits>=8) { bits-=8; raw[out++]=static_cast<std::uint8_t>((accumulator>>bits)&255); }
    }
    if(out!=raw.size() || (accumulator&((1u<<bits)-1)) || !valid(raw.data(),raw.size())) return false;
    fields(raw.data(),f); std::copy_n(raw.begin()+8,6,f.payload.begin()); return true;
}
bool encode_reply(const Frame &f,std::array<std::uint8_t,kReplyBytes> &wire) {
    if(!f.kind || f.kind>15) return false;
    header(f,wire.data()); std::copy(f.payload.begin(),f.payload.end(),wire.begin()+8); checksum(wire.data(),wire.size()); return true;
}
bool decode_reply(const std::uint8_t *p,std::size_t n,Frame &f) {
    if(!p || n!=kReplyBytes || !valid(p,n)) return false;
    fields(p,f); std::copy_n(p+8,kReplyPayload,f.payload.begin()); return true;
}
}
