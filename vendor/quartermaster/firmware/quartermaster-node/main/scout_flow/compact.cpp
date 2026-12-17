#include "compact.hpp"
#include <array>
#include <cstring>

namespace scout_v2 {
namespace {
struct View {
    const std::uint8_t *p; std::size_t n;
    View(const std::uint8_t *data=nullptr,std::size_t size=0):p(data),n(size){}
};
int nibble(std::uint8_t c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}
bool native_body(const std::uint8_t *p, std::size_t n, View &body) {
    if (!p || n < 6 || n > kNativeMax || p[0] != '@' || p[n-1] != '\n' || p[n-4] != '*') return false;
    int a = nibble(p[n-3]), b = nibble(p[n-2]);
    if (a < 0 || b < 0) return false;
    std::uint8_t x = 0;
    for (std::size_t i=1; i<n-4; ++i) {
        if (p[i] < 0x20 || p[i] > 0x7e || p[i] == '*') return false;
        x ^= p[i];
    }
    if (x != (a*16+b)) return false;
    body.p = p+1; body.n = n-5; return true;
}
bool number(View v, unsigned base, std::uint32_t limit, std::uint32_t &value) {
    if (!v.n || v.n > 10) return false;
    value = 0;
    for (std::size_t i=0; i<v.n; ++i) {
        int digit = nibble(v.p[i]);
        if (digit < 0 || static_cast<unsigned>(digit) >= base ||
            value > (limit-static_cast<unsigned>(digit))/base) return false;
        value = value*base + static_cast<unsigned>(digit);
    }
    return true;
}
bool signed_byte(View v, std::uint8_t &value) {
    bool negative = v.n && v.p[0] == '-';
    if (negative) { ++v.p; --v.n; }
    std::uint32_t n;
    if (!number(v,10,negative ? 128 : 127,n)) return false;
    value = static_cast<std::uint8_t>(negative ? -static_cast<int>(n) : static_cast<int>(n));
    return true;
}
bool hex_bytes(View v, std::uint8_t *out, std::size_t max, bool mac=false) {
    std::size_t count = mac ? 6 : v.n/2;
    if ((mac && v.n != 17) || (!mac && v.n%2) || count > max) return false;
    for (std::size_t i=0; i<count; ++i) {
        std::size_t at = i*(mac ? 3 : 2);
        int a=nibble(v.p[at]), b=nibble(v.p[at+1]);
        if (a<0 || b<0 || (mac && i<5 && v.p[at+2] != ':')) return false;
        out[i] = static_cast<std::uint8_t>(a*16+b);
    }
    return true;
}
struct Writer {
    std::array<std::uint8_t,kEncodedMax+1> b{};
    std::size_t n{};
    bool good{true};
    void byte(std::uint8_t c) { if(n<b.size()) b[n++]=c; else good=false; }
    void bytes(const std::uint8_t *p,std::size_t count) { for(std::size_t i=0;i<count;++i) byte(p[i]); }
    void text(const char *s) { bytes(reinterpret_cast<const std::uint8_t*>(s),std::strlen(s)); }
    void le(std::uint32_t v,unsigned count) { for(unsigned i=0;i<count;++i) byte(static_cast<std::uint8_t>(v>>(8*i))); }
    void num(std::uint32_t v, bool hex=false, unsigned width=0) {
        // This codec runs beneath the uplink worker's retained record buffers.
        // libc formatting adds a large nested stack frame on the target MCU.
        // Ten digits cover every uint32 decimal value (eight for hexadecimal).
        std::uint8_t digits[10];
        const unsigned base=hex ? 16 : 10;
        unsigned count=0;
        do {
            digits[count++]=static_cast<std::uint8_t>("0123456789abcdef"[v%base]);
            v/=base;
        } while(v);
        // Keep the original 16-byte formatter's supported output bound.
        if(width>=16) { good=false; return; }
        for(unsigned padding=count; padding<width; ++padding) byte('0');
        while(count) byte(digits[--count]);
    }
    void comma_num(std::uint32_t v,bool hex=false,unsigned width=0) { byte(','); num(v,hex,width); }
    void rssi(std::uint8_t v) { byte(','); if(v>=128) { byte('-'); num(256-v); } else num(v); }
    void hex(const std::uint8_t *p,std::size_t count,bool mac=false) {
        const char *digits=mac ? "0123456789ABCDEF" : "0123456789abcdef";
        for(std::size_t i=0;i<count;++i) {
            if(mac && i) byte(':');
            byte(digits[p[i]>>4]); byte(digits[p[i]&15]);
        }
    }
    void finish_native() {
        std::uint8_t x=0;
        for(std::size_t i=1;i<n;++i) x^=b[i];
        const char *d="0123456789ABCDEF";
        byte('*'); byte(d[x>>4]); byte(d[x&15]); byte('\n');
    }
};
struct Reader {
    const std::uint8_t *p; std::size_t n; std::size_t at{}; bool good{true};
    Reader(const std::uint8_t *data,std::size_t size):p(data),n(size){}
    std::uint32_t le(unsigned count) {
        std::uint32_t v=0;
        for(unsigned i=0;i<count;++i) { if(at>=n) { good=false; return 0; } v|=std::uint32_t(p[at++])<<(8*i); }
        return v;
    }
    bool bytes(std::uint8_t *out,std::size_t count) {
        if(count>n-at) { good=false; return false; }
        std::memcpy(out,p+at,count); at+=count; return true;
    }
};
bool compressed(const std::uint8_t *native,std::size_t size,Writer &out) {
    View body;
    if(!native_body(native,size,body)) return false;
    bool relay=body.n>=2 && body.p[0]=='R' && body.p[1]==',';
    std::array<std::uint8_t,6> source{};
    if(relay) {
        if(body.n<16 || body.p[14]!=',' || body.p[15]!='@' ||
           !hex_bytes({body.p+2,12},source.data(),source.size())) return false;
        body.p+=16; body.n-=16;
    }
    std::array<View,12> fields{};
    std::size_t count=0,start=0;
    for(std::size_t i=0;i<=body.n;++i) if(i==body.n || body.p[i]==',') {
        if(count>=fields.size()) return false;
        fields[count++]={body.p+start,i-start}; start=i+1;
    }
    bool wifi=count==12 && fields[0].n==1 && fields[0].p[0]=='W';
    bool ble=count==9 && fields[0].n==1 && fields[0].p[0]=='B';
    if(!wifi && !ble) return false;
    out.byte(static_cast<std::uint8_t>((relay ? 0x80 : 0)|(wifi ? 1 : 2)));
    if(relay) out.bytes(source.data(),source.size());
    for(unsigned i=1;i<=2;++i) {
        std::uint32_t v;
        if(!number(fields[i],10,0xffffffff,v)) return false;
        out.le(v,4);
    }
    std::array<std::uint8_t,6> mac{};
    if(!hex_bytes(fields[3],mac.data(),mac.size(),true)) return false;
    out.bytes(mac.data(),mac.size());
    std::uint8_t signal;
    std::uint32_t v;
    if(wifi) {
        if(!signed_byte(fields[4],signal)) return false;
        out.byte(signal);
        for(unsigned i=5;i<=10;++i) {
            unsigned bytes=i==6 ? 2 : i==10 ? 4 : 1;
            std::uint32_t limit=bytes==4 ? 0xffffffff : bytes==2 ? 65535 : 255;
            if(!number(fields[i],i==10 ? 16 : 10,limit,v)) return false;
            out.le(v,bytes);
        }
    } else {
        if(!number(fields[4],10,255,v) || !signed_byte(fields[5],signal)) return false;
        out.byte(static_cast<std::uint8_t>(v)); out.byte(signal);
        if(!number(fields[6],16,0xffffffff,v)) return false;
        out.le(v,4);
        out.byte(fields[7].n ? 1 : 0);
        if(fields[7].n && (fields[7].n!=4 || !number(fields[7],16,65535,v))) return false;
        out.le(fields[7].n ? v : 0,2);
    }
    View text=fields[wifi ? 11 : 8];
    std::array<std::uint8_t,120> decoded{};
    if(!hex_bytes(text,decoded.data(),wifi ? 32 : decoded.size())) return false;
    out.byte(static_cast<std::uint8_t>(text.n/2)); out.bytes(decoded.data(),text.n/2);
    return out.good;
}
}

bool unpack(const std::uint8_t *encoded,std::size_t size,std::uint8_t *out,std::size_t capacity,std::size_t &written) {
    written=0;
    if(!encoded || !out || !size || size>kEncodedMax) return false;
    if(encoded[0]==0) {
        View body;
        if(size-1>capacity || !native_body(encoded+1,size-1,body)) return false;
        std::memcpy(out,encoded+1,size-1); written=size-1; return true;
    }
    if(encoded[0]!=1 && encoded[0]!=2 && encoded[0]!=0x81 && encoded[0]!=0x82) return false;
    Reader r(encoded,size); unsigned tag=r.le(1); bool wifi=(tag&0x7f)==1;
    Writer w; w.byte('@');
    std::array<std::uint8_t,120> bytes{};
    if(tag&0x80) { if(!r.bytes(bytes.data(),6)) return false; w.text("R,"); w.hex(bytes.data(),6); w.text(",@"); }
    w.byte(wifi ? 'W' : 'B');
    w.comma_num(r.le(4)); w.comma_num(r.le(4));
    if(!r.bytes(bytes.data(),6)) return false;
    w.byte(','); w.hex(bytes.data(),6,true);
    if(wifi) {
        w.rssi(static_cast<std::uint8_t>(r.le(1)));
        w.comma_num(r.le(1)); w.comma_num(r.le(2));
        for(unsigned i=0;i<3;++i) w.comma_num(r.le(1));
        w.comma_num(r.le(4),true);
    } else {
        w.comma_num(r.le(1)); w.rssi(static_cast<std::uint8_t>(r.le(1))); w.comma_num(r.le(4),true);
        unsigned present=r.le(1),mfr=r.le(2);
        if(present>1 || (!present && mfr)) return false;
        w.byte(','); if(present) w.num(mfr,true,4);
    }
    unsigned text_size=r.le(1);
    if(text_size>(wifi ? 32 : bytes.size()) || !r.bytes(bytes.data(),text_size)) return false;
    w.byte(','); w.hex(bytes.data(),text_size); w.finish_native();
    if(!r.good || r.at!=r.n || !w.good || w.n>kNativeMax || w.n>capacity) return false;
    std::memcpy(out,w.b.data(),w.n); written=w.n; return true;
}

bool pack(const std::uint8_t *native,std::size_t size,std::uint8_t *out,std::size_t capacity,std::size_t &written) {
    written=0; View body;
    if(!out || !native_body(native,size,body)) return false;
    Writer candidate;
    std::array<std::uint8_t,kNativeMax> restored{}; std::size_t restored_size=0;
    if(compressed(native,size,candidate) && candidate.n<size+1 &&
       unpack(candidate.b.data(),candidate.n,restored.data(),restored.size(),restored_size) &&
       restored_size==size && std::memcmp(native,restored.data(),size)==0) {
        if(candidate.n>capacity) return false;
        std::memcpy(out,candidate.b.data(),candidate.n); written=candidate.n; return true;
    }
    if(size+1>capacity) return false;
    out[0]=0; std::memcpy(out+1,native,size); written=size+1; return true;
}
}
