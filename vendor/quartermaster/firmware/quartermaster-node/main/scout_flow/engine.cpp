#include "engine.hpp"
#include <algorithm>
#include <limits>
namespace scout_v2 {
namespace {
void add(std::uint32_t &n,std::uint32_t amount=1) { n=amount>0xffffffff-n ? 0xffffffff : n+amount; }
void put16(std::uint8_t *p,std::uint16_t n) { p[0]=static_cast<std::uint8_t>(n); p[1]=static_cast<std::uint8_t>(n>>8); }
void put32(std::uint8_t *p,std::uint32_t n) { for(unsigned i=0;i<4;++i) p[i]=static_cast<std::uint8_t>(n>>(8*i)); }
std::uint16_t get16(const std::uint8_t *p) { return static_cast<std::uint16_t>(p[0]|unsigned(p[1])<<8); }
bool zero(const Frame &f,std::size_t first=0) { return std::all_of(f.payload.begin()+first,f.payload.end(),[](std::uint8_t b){return !b;}); }
bool same(const Frame &a,const Frame &b) { return a.kind==b.kind && a.session==b.session && a.sequence==b.sequence && a.fragment==b.fragment && a.payload==b.payload; }
}
Result Engine::response(std::uint8_t kind,std::uint16_t seq,std::uint8_t fragment) const {
    Result r; r.emit=true; r.frame.kind=kind; r.frame.session=session_; r.frame.sequence=seq; r.frame.fragment=fragment; return r;
}
Result Engine::abort() {
    Result r; r.release_tx=active_;
    if(active_) retired_=session_;
    add(counters_.abandoned,static_cast<std::uint32_t>(count_));
    if(command_ready_ || (command_fragments_ && !command_complete_)) add(counters_.command_abandoned);
    active_=false; session_=0; count_=0; current_=-1; records_={}; ack_valid_=false; control_run_=0;
    command_={}; command_sequence_=command_size_=command_fragments_=0; command_ready_=command_complete_=false;
    return r;
}
Result Engine::tick(std::uint32_t now) {
    if(active_ && std::uint32_t(now-last_request_)>=kLeaseMs) return abort();
    return {};
}
std::size_t Engine::capacity(Priority p) const {
    if(!active_ || next_sequence_>65535) return 0;
    bool control=p==Priority::Control;
    auto limit=control ? kRecords-1 : kRecords-kControlReserve;
    auto members=static_cast<std::size_t>(std::count_if(records_.begin(),records_.end(),
        [control](const Record &r){return r.used && r.control==control;}));
    return members<limit && count_<kRecords ? std::min(limit-members,kRecords-count_) : 0;
}
Accepted Engine::enqueue(const std::uint8_t *native,std::size_t size,std::uint32_t serialized,
                         std::uint32_t now,Priority priority,std::uint32_t expected_generation,std::uint32_t native_uncertainty_ms) {
    if(!active_ || expected_generation!=generation_ || std::uint32_t(now-last_request_)>=kLeaseMs) return Accepted::Inactive;
    if(next_sequence_>65535 || order_==std::numeric_limits<std::uint64_t>::max()) return Accepted::Exhausted;
    if(std::uint32_t(now-serialized)>=0x80000000 || std::uint32_t(serialized-opened_)>=0x80000000) {
        add(counters_.invalid); return Accepted::Invalid;
    }
    if(!capacity(priority)) { add(counters_.refused_full); return Accepted::Full; }
    auto it=std::find_if(records_.begin(),records_.end(),[](const Record &r){return !r.used;});
    if(it==records_.end()) { add(counters_.refused_full); return Accepted::Full; }
    std::size_t encoded=0;
    if(!pack(native,size,it->bytes.data()+kEnvelope,kEncodedMax,encoded)) { add(counters_.invalid); return Accepted::Invalid; }
    put16(it->bytes.data(),static_cast<std::uint16_t>(encoded)); put32(it->bytes.data()+2,serialized);
    put32(it->bytes.data()+10,native_uncertainty_ms);
    // First-served uptime at bytes6..9 is frozen by poll(), never by enqueue().
    it->size=encoded+kEnvelope; it->order=++order_; it->control=priority==Priority::Control; it->used=true;
    ++count_; add(counters_.accepted); return Accepted::Yes;
}
Result Engine::poll(std::uint16_t seq,std::uint8_t fragment,std::uint32_t now) {
    if(current_<0) {
        if(seq || fragment) return {};
        if(!count_ || next_sequence_>65535) {
            auto r=response(Empty); put32(r.frame.payload.data(),now);
            r.frame.payload[4]=static_cast<std::uint8_t>(count_);
            r.frame.payload[5]=(next_sequence_>65535 ? 1 : 0)|(next_command_>65535 ? 2 : 0); return r;
        }
        int control=-1,data=-1;
        for(std::size_t i=0;i<records_.size();++i) {
            const auto &candidate=records_[i];
            if(!candidate.used) continue;
            int &selected=candidate.control ? control : data;
            if(selected<0 || candidate.order<records_[selected].order) selected=static_cast<int>(i);
        }
        current_=control>=0 && (data<0 || control_run_<4) ? control : data;
        auto &record=records_[current_]; record.sequence=static_cast<std::uint16_t>(next_sequence_++);
        control_run_=record.control ? static_cast<std::uint8_t>(std::min<unsigned>(4,control_run_+1)) : 0;
        put32(record.bytes.data()+6,now);
    }
    auto &record=records_[current_];
    if((!seq && fragment) || (seq && seq!=record.sequence)) return {};
    auto offset=std::size_t(fragment)*kReplyPayload;
    if(offset>=record.size) return {};
    auto mask=static_cast<std::uint16_t>(1u<<fragment);
    if(record.served&mask) add(counters_.replay);
    record.served|=mask;
    auto r=response(Data,record.sequence,fragment);
    std::copy_n(record.bytes.begin()+offset,std::min(kReplyPayload,record.size-offset),r.frame.payload.begin());
    return r;
}
Result Engine::receive(const std::uint8_t *wire,std::size_t size,std::uint32_t now) {
    auto expired=tick(now); if(expired.release_tx) return expired;
    Frame q;
    if(!decode_request(wire,size,q)) { add(counters_.invalid); return {}; }
    if(q.kind==Open) {
        if(!q.session || q.sequence || q.fragment || !zero(q)) return {};
        if(!active_) {
            if(q.session==retired_ || generation_==0xffffffff) return {};
            active_=true; session_=q.session; ++generation_; next_sequence_=next_command_=1; opened_=now;
        } else if(q.session!=session_) return {};
        last_request_=now;
        auto r=response(Opened); put32(r.frame.payload.data(),opened_); put16(r.frame.payload.data()+4,kNativeMax);
        r.frame.payload[6]=2; r.frame.payload[7]=kRecords; r.frame.payload[8]=kControlReserve;
        r.frame.payload[9]=reset_reason_; r.frame.payload[10]=1; // Reset metadata format 1; bytes 11..20 stay zero.
        return r;
    }
    if(!active_ || q.session!=session_) return {};
    if(q.kind==Command) return command(q,now);
    if(q.kind==Close && !q.sequence && !q.fragment && zero(q)) return abort();
    if((q.kind==Clock || q.kind==Status) && !q.sequence && !q.fragment && zero(q)) {
        last_request_=now; auto r=response(q.kind==Clock ? Time : Stats);
        put32(r.frame.payload.data(),now); r.frame.payload[4]=static_cast<std::uint8_t>(count_);
        r.frame.payload[5]=(next_sequence_>65535 ? 1 : 0)|(next_command_>65535 ? 2 : 0);
        put32(r.frame.payload.data()+6,counters_.refused_full); put32(r.frame.payload.data()+10,counters_.abandoned);
        put32(r.frame.payload.data()+14,counters_.invalid); return r;
    }
    if(q.kind==AckAndPoll && zero(q,2)) {
        if(ack_valid_ && same(q,last_ack_)) { last_request_=now; add(counters_.replay); return ack_response_; }
        if(current_<0) return {};
        auto &record=records_[current_];
        auto fragments=(record.size+kReplyPayload-1)/kReplyPayload;
        auto all=static_cast<std::uint16_t>((1u<<fragments)-1);
        if(q.sequence!=record.sequence || q.fragment!=fragments-1 || record.served!=all ||
           get16(q.payload.data())!=crc16(record.bytes.data(),record.size)) return {};
        record={}; current_=-1; --count_; last_request_=now;
        last_ack_=q; ack_valid_=true; ack_response_=poll(0,0,now); return ack_response_;
    }
    if(q.kind==Poll && zero(q)) {
        auto r=poll(q.sequence,q.fragment,now); if(r.emit) last_request_=now; return r;
    }
    return {};
}
Result Engine::command(const Frame &q,std::uint32_t now) {
    constexpr std::size_t width=6;
    auto offset=std::size_t(q.fragment)*width;
    if(!q.sequence || offset>=command_.size()) return {};
    if(q.sequence==command_sequence_ && q.fragment<command_fragments_) {
        auto amount=std::min(width,std::size_t(command_size_)-offset);
        if(!std::equal(command_.begin()+offset,command_.begin()+offset+amount,q.payload.begin()) || !zero(q,amount)) return {};
        last_request_=now; return response(command_complete_ && offset+width>=command_size_ ? CommandAccepted : CommandAck,q.sequence,q.fragment);
    }
    if(q.sequence!=next_command_ || command_ready_) return {};
    if(!q.fragment) {
        auto length=get16(q.payload.data());
        if(!length || length>kNativeMax || !zero(q,4) || (command_fragments_ && !command_complete_)) return {};
        command_={}; command_sequence_=q.sequence; command_size_=length+6; command_fragments_=0; command_complete_=false;
    }
    if(q.sequence!=command_sequence_ || q.fragment!=command_fragments_ || offset>=command_size_) return {};
    auto amount=std::min(width,std::size_t(command_size_)-offset);
    if(!zero(q,amount)) return {};
    std::copy_n(q.payload.begin(),amount,command_.begin()+offset); ++command_fragments_;
    bool last=offset+width>=command_size_;
    if(last) {
        if(get16(command_.data()+2)!=crc16(command_.data()+6,command_size_-6)) {
            command_fragments_=command_size_=command_sequence_=0; next_command_=65536; return {};
        }
        command_ready_=command_complete_=true; ++next_command_; add(counters_.commands);
    }
    last_request_=now; return response(last ? CommandAccepted : CommandAck,q.sequence,q.fragment);
}
bool Engine::take_command(std::uint8_t *out,std::size_t cap,std::size_t &written) {
    written=0;
    if(!command_ready_ || !out || cap<std::size_t(command_size_-6)) return false;
    written=command_size_-6; std::copy_n(command_.begin()+6,written,out); command_ready_=false; return true;
}
}
