// SPDX-License-Identifier: GPL-2.0-or-later
// Port of RpkViewportResource and ArchiveQualityEditor from DriveClub Recomp Android.
#pragma once

#include <algorithm>
#include <array>
#include <charconv>
#include <cstdint>
#include <map>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "core/file_sys/driveclub_archive.h"

namespace Core::FileSys::DriveclubArchive {

enum class QualityPatch : u8 { DistantCasters = 1, MirrorLod = 2, DistantFilter = 4, LocalSpots = 8 };

inline std::optional<QualityPatch> ParseQualityPatch(std::string_view value) {
    if (value == "distant_casters") return QualityPatch::DistantCasters;
    if (value == "mirror_lod") return QualityPatch::MirrorLod;
    if (value == "distant_filter") return QualityPatch::DistantFilter;
    if (value == "local_spots") return QualityPatch::LocalSpots;
    return {};
}

inline bool IsGlobalPackPath(std::string_view path) {
    constexpr std::string_view app = "/APP0/GLOBAL.RPK";
    constexpr std::string_view host = "/HOSTAPP/GLOBAL.RPK";
    return std::ranges::equal(path, app, {}, CanonicalCharacter) ||
           std::ranges::equal(path, host, {}, CanonicalCharacter);
}

namespace ViewportQuality {

class PackReader {
public:
    explicit PackReader(std::span<u8> remaining) : remaining{remaining} {}

    std::span<u8> Take(size_t count) {
        if (count > remaining.size()) throw std::runtime_error("truncated RPK record");
        auto bytes = remaining.first(count);
        remaining = remaining.subspan(count);
        return bytes;
    }

    u16 Short() {
        const auto data = Take(2);
        return u16(data[0]) | u16(data[1]) << 8;
    }

    u32 Word() { return Read32(Take(4).data()); }
    u64 Long() { return Read64(Take(8).data()); }

    void Expect(std::string_view marker) {
        const auto bytes = Take(marker.size());
        if (!std::ranges::equal(bytes, marker)) throw std::runtime_error("invalid RPK signature");
    }

private:
    std::span<u8> remaining;
};

inline bool IsQualityName(std::span<const u8> pool, size_t offset) {
    if (offset >= pool.size()) throw std::runtime_error("RPK name outside pool");
    const auto bytes = pool.subspan(offset);
    const auto end = std::ranges::find(bytes, 0);
    if (end == bytes.end()) throw std::runtime_error("unterminated RPK name");
    const auto canonical = CanonicalName({
        reinterpret_cast<const char*>(bytes.data()), static_cast<size_t>(end - bytes.begin())});
    const auto basename = std::string_view(canonical).substr(canonical.find_last_of('/') + 1);
    return basename == "VIEWPORTQUALITY.XML" || basename == "VIEWPORTQUALITY";
}

inline std::span<u8> LocateQualityXml(std::span<u8> pack) {
    if (pack.size() > MaxPackSize) throw std::runtime_error("RPK exceeds supported size");
    PackReader header{pack};
    header.Expect("EVOSLITL");
    constexpr std::string_view title = "Resource PacK file";
    if (header.Word() != title.size()) throw std::runtime_error("invalid RPK title length");
    header.Expect(title);
    header.Word(); // TOC size
    const auto toc = header.Word();
    if (toc < 20 + title.size() || toc > pack.size())
        throw std::runtime_error("invalid RPK TOC offset");

    PackReader table{pack.subspan(toc)};
    table.Expect("EVOSLITL");
    const auto info_id = table.Long();
    const auto version = table.Word();
    if (info_id >> 48 != 1 || table.Word() != 0x11111111)
        throw std::runtime_error("invalid RPK resource table");
    const auto count = table.Word();
    if (count > 1'000'000) throw std::runtime_error("invalid RPK resource count");
    table.Take(8); // alias and dependency counts
    const auto names_size = table.Word();
    const auto paths_size = table.Word();
    if (version >= 0x40002) table.Take(8);
    table.Take(8); // root identifier
    const auto names = table.Take(names_size);
    const auto paths = table.Take(paths_size);

    struct Entry {
        u64 id;
        u32 size;
        u32 offset;
    };
    std::optional<Entry> selected;
    std::vector<u32> offsets;
    offsets.reserve(count);
    for (u32 index = 0; index < count; ++index) {
        const Entry entry{table.Long(), table.Word(), table.Word()};
        if (entry.offset >= pack.size()) throw std::runtime_error("RPK resource outside pack");
        offsets.push_back(entry.offset);
        table.Take(8 * size_t(table.Short()));
        bool named = false;
        for (auto pool : {names, paths}) {
            const auto aliases = table.Short();
            for (u16 alias = 0; alias < aliases; ++alias) {
                named |= IsQualityName(pool, table.Word());
            }
        }
        if (!named || entry.id >> 48 != 39) continue;
        if (selected) throw std::runtime_error("ambiguous viewportquality.xml");
        selected = entry;
    }

    constexpr size_t resource_header = 24;
    if (!selected || selected->size < resource_header ||
        selected->size > pack.size() - selected->offset)
        throw std::runtime_error("invalid viewportquality.xml resource extent");
    size_t boundary = selected->offset + size_t(selected->size);
    if (toc > selected->offset) boundary = std::min(boundary, size_t(toc));
    for (const auto offset : offsets) {
        if (offset > selected->offset) boundary = std::min(boundary, size_t(offset));
    }
    PackReader resource{pack.subspan(selected->offset, boundary - selected->offset)};
    resource.Expect("EVOSLITL");
    if (resource.Long() != selected->id) throw std::runtime_error("RPK XML identifier mismatch");
    resource.Word(); // XML resource version
    const auto length = resource.Word();
    if (!length || length > (4u << 20)) throw std::runtime_error("invalid RPK XML length");
    return resource.Take(length);
}

struct Edit {
    size_t start, end;
    std::string value;
};

struct Attribute {
    size_t start, end;
    std::string_view value;
};

struct Tag {
    std::string_view name;
    size_t insert, close;
    bool empty, recovered{};
    std::vector<size_t> children;
    std::map<std::string_view, Attribute> attributes;

    std::string_view Value(std::string_view key) const {
        const auto found = attributes.find(key);
        return found == attributes.end() ? std::string_view{} : found->second.value;
    }
};

struct Document {
    std::vector<Tag> tags;
    std::vector<Edit> padding;
    std::vector<std::pair<std::string_view, std::string_view>> recovered;
    size_t end{};

    const Tag* Child(const Tag& parent, std::string_view type,
                     std::optional<std::string_view> name = {}) const {
        const Tag* match = nullptr;
        for (const auto index : parent.children) {
            const auto& tag = tags[index];
            if (tag.name != type || (name && tag.Value("name") != *name)) continue;
            if (match) return nullptr;
            match = &tag;
        }
        return match;
    }
};

inline bool IsWhitespace(char c) {
    return c == ' ' || (c >= '\t' && c <= '\r');
}

inline std::string_view Trim(std::string_view text) {
    while (!text.empty() && IsWhitespace(text.front())) text.remove_prefix(1);
    while (!text.empty() && IsWhitespace(text.back())) text.remove_suffix(1);
    return text;
}

inline std::string_view DeclarationEnd(std::string_view text) {
    if (text.starts_with("<!--")) return "-->";
    if (text.starts_with("<![CDATA[")) return "]]>";
    if (text.starts_with("<?")) return "?>";
    return {};
}

inline size_t SkipDeclaration(std::string_view xml, size_t start, std::string_view terminal) {
    const auto end = xml.find(terminal, start + 2);
    if (end == xml.npos) throw std::runtime_error("unterminated XML declaration");
    return end + terminal.size();
}

inline size_t TagEnd(std::string_view xml, size_t start) {
    char quote = 0;
    for (size_t at = start + 1; at < xml.size(); ++at) {
        const auto c = xml[at];
        if (quote) {
            if (c == quote) quote = 0;
        } else if (c == '\'' || c == '"') {
            quote = c;
        } else if (c == '>') {
            return at;
        }
    }
    throw std::runtime_error("unterminated viewport quality tag");
}

inline bool AttributeStart(char c) {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_';
}

inline bool AttributeCharacter(char c) {
    return AttributeStart(c) || (c >= '0' && c <= '9') || c == '.' || c == ':' || c == '-';
}

inline void ReadAttributes(Tag& tag, std::string_view xml, size_t at) {
    const auto skip_space = [&] {
        while (at < tag.insert && IsWhitespace(xml[at])) ++at;
    };
    skip_space();
    while (at < tag.insert) {
        if (!AttributeStart(xml[at])) throw std::runtime_error("invalid XML attribute name");
        const auto start = at++;
        while (at < tag.insert && AttributeCharacter(xml[at])) ++at;
        const auto name = xml.substr(start, at - start);
        skip_space();
        if (at == tag.insert || xml[at++] != '=') throw std::runtime_error("missing XML equals");
        skip_space();
        if (at == tag.insert || (xml[at] != '"' && xml[at] != '\''))
            throw std::runtime_error("unquoted XML attribute");
        const auto quote = xml[at++];
        const auto end = xml.find(quote, at);
        if (end >= tag.insert) throw std::runtime_error("unterminated XML attribute");
        if (!tag.attributes.emplace(name, Attribute{at, end, xml.substr(at, end - at)}).second)
            throw std::runtime_error("duplicate XML attribute");
        at = end + 1;
        skip_space();
    }
}

inline Document Parse(std::string_view xml) {
    Document doc;
    std::vector<size_t> stack;
    for (size_t at = 0; at < xml.size();) {
        const auto start = xml.find('<', at);
        if (start == xml.npos) break;
        if (start > at && Trim(xml.substr(at, start - at)).empty())
            doc.padding.push_back({at, start, {}});
        if (const auto terminal = DeclarationEnd(xml.substr(start)); !terminal.empty()) {
            at = SkipDeclaration(xml, start, terminal);
            if (terminal == "-->") doc.padding.push_back({start, at, {}});
            continue;
        }
        if (xml.substr(start).starts_with("<!"))
            throw std::runtime_error("unsupported XML declaration");
        const auto end = TagEnd(xml, start);
        const bool closing = xml[start + 1] == '/';
        const auto name_start = start + (closing ? 2 : 1);
        size_t name_end = name_start;
        while (name_end < end && !IsWhitespace(xml[name_end]) && xml[name_end] != '/') ++name_end;
        const auto name = xml.substr(name_start, name_end - name_start);
        if (name.empty()) throw std::runtime_error("empty XML tag");
        at = end + 1;
        if (closing) {
            const auto match = std::find_if(stack.rbegin(), stack.rend(), [&](size_t index) {
                return doc.tags[index].name == name;
            });
            if (match == stack.rend()) throw std::runtime_error("unexpected XML closing tag");
            const auto matching_tag = *match;
            while (stack.back() != matching_tag) {
                auto& node = doc.tags[stack.back()];
                node.close = start;
                node.recovered = true;
                doc.recovered.emplace_back(node.name, name);
                stack.pop_back();
            }
            doc.tags[matching_tag].close = start;
            stack.pop_back();
            if (stack.empty()) {
                doc.end = at;
                return doc;
            }
            continue;
        }

        size_t last = end;
        while (last > name_end && IsWhitespace(xml[last - 1])) --last;
        const bool empty = last > name_end && xml[last - 1] == '/';
        const size_t insert = empty ? last - 1 : end;
        const auto index = doc.tags.size();
        if (index == 0 && (name != "ViewportQuality" || empty))
            throw std::runtime_error("expected ViewportQuality root");
        Tag tag{name, insert, insert, empty, false, {}, {}};
        ReadAttributes(tag, xml, name_end);
        if (!stack.empty()) doc.tags[stack.back()].children.push_back(index);
        doc.tags.push_back(std::move(tag));
        if (!empty) stack.push_back(index);
    }
    throw std::runtime_error("incomplete ViewportQuality XML");
}

inline void Set(const Tag& tag, std::string_view name, const std::string& value,
                std::vector<Edit>& edits) {
    const auto found = tag.attributes.find(name);
    if (found == tag.attributes.end()) {
        if (!tag.recovered)
            edits.push_back({tag.insert, tag.insert, " " + std::string(name) + "=\"" + value + "\""});
    } else if (found->second.value != value) {
        edits.push_back({found->second.start, found->second.end, value});
    }
}

inline void Append(const Tag& tag, const std::string& child, std::vector<Edit>& edits) {
    if (tag.recovered) return;
    if (tag.empty) {
        edits.push_back({tag.insert, tag.insert + 1, ">" + child + "</" + std::string(tag.name)});
    } else {
        edits.push_back({tag.close, tag.close, child});
    }
}

// Match the Port's exact decimal arithmetic. Values are restricted to at most
// 32 significant digits and a scale between -32 and 32 before multiplication.
inline std::optional<std::string> Tuned(std::string_view text, bool shadow) {
    text = Trim(text);
    const bool negative = text.starts_with('-');
    if (negative || text.starts_with('+')) text.remove_prefix(1);
    __int128 digits = 0;
    int precision = 0, scale = 0;
    bool fraction = false, has_digit = false;
    while (!text.empty()) {
        const char c = text.front();
        if (c == '.' && !fraction) {
            fraction = true;
        } else if (c >= '0' && c <= '9') {
            has_digit = true;
            if (precision || c != '0') ++precision;
            if (precision > 32) return {};
            digits = 10 * digits + c - '0';
            if (fraction) ++scale;
        } else {
            break;
        }
        text.remove_prefix(1);
    }
    if (!has_digit) return {};
    if (!text.empty()) {
        if (text.front() != 'e' && text.front() != 'E') return {};
        text.remove_prefix(1);
        if (text.starts_with('+')) {
            text.remove_prefix(1);
            if (text.starts_with('-')) return {};
        }
        int exponent = 0;
        const auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), exponent);
        if (error != std::errc{} || end != text.data() + text.size() ||
            exponent < -32 || exponent > 4 * 1024 * 1024) return {};
        scale -= exponent;
    }
    if (scale < -32 || scale > 32) return {};

    // Normalize to 32 fractional digits only after bounding the magnitude.
    // 10 * 10^32 and the scaled shadow product both fit in 128 bits.
    __int128 factor = 1;
    for (int i = 0; i < 32; ++i) factor *= 10;
    const __int128 limit = shadow ? factor / 10 : factor * 10;
    if (digits > limit || (shadow && (negative || digits == 0))) return {};
    for (int i = scale; i < 32; ++i) {
        if (digits > limit / 10) return {};
        digits *= 10;
    }
    if (negative) digits = -digits;
    // Use two extra fractional digits for a shadow product ending in .25 or .75.
    int fraction_digits = shadow ? 34 : 32;
    __int128 result = shadow ? 125 * digits : digits + factor / 2;
    const bool result_negative = result < 0;
    if (result_negative) result = -result;
    std::string value;
    do {
        value.push_back(static_cast<char>('0' + result % 10));
        result /= 10;
    } while (result);
    value.resize(std::max(value.size(), size_t(fraction_digits + 1)), '0');
    value.insert(fraction_digits, 1, '.');
    std::ranges::reverse(value);
    while (value.back() == '0') value.pop_back();
    if (value.back() == '.') value.pop_back();
    if (result_negative) value.insert(value.begin(), '-');
    return value;
}

inline const Tag* Inherited(const Document& doc, const Tag& config, std::string_view tag,
                            std::string_view attribute) {
    auto parent = config.Value("parent");
    for (int depth = 0; depth < 16 && !parent.empty(); ++depth) {
        const auto* next = doc.Child(doc.tags.front(), "Configuration", parent);
        if (!next || next == &config) return nullptr;
        if (const auto* entry = doc.Child(*next, "SolQualityTag", tag)) {
            if (const auto* settings = doc.Child(*entry, "Settings");
                settings && settings->attributes.contains(attribute)) return settings;
        }
        parent = next->Value("parent");
    }
    return nullptr;
}

inline void Tune(const Document& doc, const Tag& config, bool shadow, std::vector<Edit>& edits) {
    const std::string_view attribute = shadow ? "shadowCullThreshold" : "lodBias";
    std::string missing;
    for (const std::string_view name : {"static_objects", "ground", "transient"}) {
        const auto* tag = doc.Child(config, "SolQualityTag", name);
        const auto* settings = tag ? doc.Child(*tag, "Settings") : nullptr;
        const auto* source = settings && settings->attributes.contains(attribute)
            ? settings : shadow ? nullptr : Inherited(doc, config, name, attribute);
        if (!source) continue;
        const auto value = Tuned(source->Value(attribute), shadow);
        if (!value) continue;
        if (settings) {
            Set(*settings, attribute, *value, edits);
        } else {
            const auto child = "<Settings " + std::string(attribute) + "=\"" + *value + "\"/>";
            if (tag) {
                Append(*tag, child, edits);
            } else {
                missing += "<SolQualityTag name=\"" + std::string(name) + "\">" + child +
                           "</SolQualityTag>";
            }
        }
    }
    if (!missing.empty()) Append(config, missing, edits);
}

inline bool HasNestedConfig(const Document& doc, const Tag& tag) {
    auto pending = tag.children;
    while (!pending.empty()) {
        const auto& child = doc.tags[pending.back()];
        pending.pop_back();
        if (child.name == "Configuration") return true;
        pending.insert(pending.end(), child.children.begin(), child.children.end());
    }
    return false;
}

inline bool IsOriginalFilter(std::string_view value) {
    const auto dot = value.find('.');
    const auto base = value.substr(0, dot);
    return (base == "8" || base == "16" || base == "32") &&
           (dot == value.npos || (dot + 1 < value.size() &&
                    std::ranges::all_of(value.substr(dot + 1), [](char c) { return c == '0'; })));
}

inline void CollectEdits(const Document& doc, QualityPatch patch, std::vector<Edit>& edits) {
    for (const auto index : doc.tags.front().children) {
        const auto& config = doc.tags[index];
        if (config.name != "Configuration" || HasNestedConfig(doc, config)) continue;
        const auto name = config.Value("name");
        const bool race = name == "default" || name == "OnePlayer2D" || name == "OnePlayer2DInCar";
        const bool mirror = name == "RearView" || name == "RearViewTunnel" || name == "RearViewMirror";
        if (patch == QualityPatch::MirrorLod && mirror) {
            Tune(doc, config, false, edits);
        } else if (patch == QualityPatch::DistantCasters && race) {
            Tune(doc, config, true, edits);
        } else if (patch == QualityPatch::DistantFilter && race) {
            for (auto split_id : config.children) {
                const auto& split = doc.tags[split_id];
                const auto number = split.Value("split");
                if (split.name != "ShadowSplit" || (number != "1" && number != "2" && number != "3"))
                    continue;
                const auto duplicates = std::ranges::count_if(config.children, [&](size_t entry) {
                    return doc.tags[entry].name == "ShadowSplit" &&
                           doc.tags[entry].Value("split") == number;
                });
                if (duplicates == 1 && (!split.attributes.contains("numLookups") ||
                    IsOriginalFilter(split.Value("numLookups")))) Set(split, "numLookups", "4", edits);
            }
        } else if (patch == QualityPatch::LocalSpots && race) {
            const auto* lighting = doc.Child(config, "Lighting");
            if (!lighting || !lighting->attributes.contains("maxShadowCastingSpots")) continue;
            auto original = lighting->Value("maxShadowCastingSpots");
            if (original.starts_with('+')) original.remove_prefix(1);
            int count = 0;
            const auto [end, error] = std::from_chars(original.data(), original.data() + original.size(), count);
            if (error == std::errc{} && end == original.data() + original.size() &&
                count >= 5 && count <= 128)
                Set(*lighting, "maxShadowCastingSpots", std::to_string(std::max(4, count - count / 4)), edits);
        }
    }
}

inline std::string EditXml(std::string_view original, const Document& doc, QualityPatch patch) {
    if (!doc.Child(doc.tags.front(), "Configuration", "default"))
        throw std::runtime_error("missing or ambiguous default ViewportQuality configuration");
    std::vector<Edit> edits;
    CollectEdits(doc, patch, edits);
    if (edits.empty()) throw std::runtime_error("no matching original ViewportQuality fields");

    auto growth = std::ptrdiff_t{};
    for (const auto& edit : edits)
        growth += std::ptrdiff_t(edit.value.size()) - std::ptrdiff_t(edit.end - edit.start);
    for (const auto& gap : doc.padding) {
        if (growth <= 0) break;
        if (std::ranges::any_of(edits, [&](const Edit& edit) {
            return (edit.start >= gap.start && edit.start < gap.end) ||
                   (edit.end > gap.start && edit.end <= gap.end);
        })) continue;
        edits.push_back(gap);
        growth -= std::ptrdiff_t(gap.end - gap.start);
    }
    if (growth > 0) throw std::runtime_error("insufficient room in ViewportQuality resource");

    std::stable_sort(edits.begin(), edits.end(), [](const Edit& first, const Edit& second) {
        return std::pair{first.start, first.end} < std::pair{second.start, second.end};
    });
    std::string changed;
    changed.reserve(original.size());
    size_t at = 0;
    for (const auto& edit : edits) {
        if (edit.start < at) throw std::runtime_error("overlapping ViewportQuality edits");
        changed.append(original.substr(at, edit.start - at));
        changed.append(edit.value);
        at = edit.end;
    }
    changed.append(original.substr(at));
    const auto edited = Parse(changed);
    if (changed.size() > original.size() || edited.recovered != doc.recovered)
        throw std::runtime_error("ViewportQuality structure changed");
    changed.insert(edited.tags.front().close, original.size() - changed.size(), ' ');
    return changed;
}

} // namespace ViewportQuality

inline bool ApplyQualityPatch(std::span<u8> pack, QualityPatch patch, std::string& error) {
    using namespace ViewportQuality;
    try {
        auto resource = LocateQualityXml(pack);
        const std::string_view xml{reinterpret_cast<const char*>(resource.data()), resource.size()};
        size_t start = xml.starts_with("\xef\xbb\xbf") ? 3 : 0;
        for (;;) {
            while (start < xml.size() && IsWhitespace(xml[start])) ++start;
            const auto terminal = DeclarationEnd(xml.substr(start));
            if (terminal.empty() || terminal == "]]>") break;
            start = SkipDeclaration(xml, start, terminal);
        }
        if (!xml.substr(start).starts_with('<')) throw std::runtime_error("missing XML root");
        const auto doc = Parse(xml.substr(start));
        const auto changed = EditXml(xml.substr(start, doc.end), doc, patch);
        std::ranges::copy(changed, resource.begin() + start);
        error.clear();
        return true;
    } catch (const std::runtime_error& ex) {
        error = ex.what();
        return false;
    }
}

} // namespace Core::FileSys::DriveclubArchive
