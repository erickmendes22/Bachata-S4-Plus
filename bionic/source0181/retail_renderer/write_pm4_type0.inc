constexpr bool WritePm4Type0Registers(std::span<u32> registers, std::span<const u32> packet) {
    if (packet.empty() || packet.front() >> 30 != 0 ||
        Pm4PacketDwords(packet.front()) != packet.size()) {
        return false;
    }
    const u32 base = Pm4Type0Base(packet.front());
    const auto values = packet.subspan(1);
    if (base >= registers.size() || values.size() > registers.size() - base) {
        return false;
    }
    std::copy(values.begin(), values.end(), registers.begin() + base);
    return true;
}

