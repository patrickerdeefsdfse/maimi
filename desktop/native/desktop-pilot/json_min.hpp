#pragma once
// Minimal strict UTF-8 JSON parser & serializer (zero external dependencies).

#include <cctype>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <map>
#include <stdexcept>
#include <string>
#include <variant>
#include <vector>

namespace jmin {

struct Value;
using Object = std::map<std::string, Value>;
using Array = std::vector<Value>;

struct Value {
    using Storage = std::variant<std::nullptr_t, bool, int64_t, double, std::string, Array, Object>;
    Storage data;

    Value() : data(nullptr) {}
    Value(std::nullptr_t) : data(nullptr) {}
    Value(bool b) : data(b) {}
    Value(int i) : data(static_cast<int64_t>(i)) {}
    Value(int64_t i) : data(i) {}
    Value(double d) : data(d) {}
    Value(const char* s) : data(std::string(s ? s : "")) {}
    Value(std::string s) : data(std::move(s)) {}
    Value(Array a) : data(std::move(a)) {}
    Value(Object o) : data(std::move(o)) {}

    bool is_null() const { return std::holds_alternative<std::nullptr_t>(data); }
    bool is_bool() const { return std::holds_alternative<bool>(data); }
    bool is_int() const { return std::holds_alternative<int64_t>(data); }
    bool is_double() const { return std::holds_alternative<double>(data); }
    bool is_number() const { return is_int() || is_double(); }
    bool is_string() const { return std::holds_alternative<std::string>(data); }
    bool is_array() const { return std::holds_alternative<Array>(data); }
    bool is_object() const { return std::holds_alternative<Object>(data); }

    bool as_bool(bool def = false) const { return is_bool() ? std::get<bool>(data) : def; }
    int64_t as_int(int64_t def = 0) const {
        if (is_int()) return std::get<int64_t>(data);
        if (is_double()) return static_cast<int64_t>(std::get<double>(data));
        return def;
    }
    double as_double(double def = 0.0) const {
        if (is_double()) return std::get<double>(data);
        if (is_int()) return static_cast<double>(std::get<int64_t>(data));
        return def;
    }
    const std::string& as_string() const {
        static const std::string empty;
        return is_string() ? std::get<std::string>(data) : empty;
    }
    const Array& as_array() const {
        static const Array empty;
        return is_array() ? std::get<Array>(data) : empty;
    }
    const Object& as_object() const {
        static const Object empty;
        return is_object() ? std::get<Object>(data) : empty;
    }
    bool has(const std::string& k) const {
        if (!is_object()) return false;
        return std::get<Object>(data).count(k) > 0;
    }
    const Value& get(const std::string& k) const {
        static const Value nil;
        if (!is_object()) return nil;
        const auto& obj = std::get<Object>(data);
        auto it = obj.find(k);
        return it == obj.end() ? nil : it->second;
    }
};

inline void append_escaped(std::string& out, const std::string& s) {
    out.push_back('"');
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    out.push_back('"');
}

inline void dump_to(std::string& out, const Value& v) {
    if (v.is_null()) {
        out += "null";
    } else if (v.is_bool()) {
        out += std::get<bool>(v.data) ? "true" : "false";
    } else if (v.is_int()) {
        out += std::to_string(std::get<int64_t>(v.data));
    } else if (v.is_double()) {
        double d = std::get<double>(v.data);
        if (!std::isfinite(d)) {
            out += "null";
        } else {
            char buf[64];
            std::snprintf(buf, sizeof(buf), "%.6g", d);
            out += buf;
        }
    } else if (v.is_string()) {
        append_escaped(out, std::get<std::string>(v.data));
    } else if (v.is_array()) {
        out.push_back('[');
        const auto& a = std::get<Array>(v.data);
        for (size_t i = 0; i < a.size(); ++i) {
            if (i) out.push_back(',');
            dump_to(out, a[i]);
        }
        out.push_back(']');
    } else if (v.is_object()) {
        out.push_back('{');
        const auto& o = std::get<Object>(v.data);
        bool first = true;
        for (const auto& kv : o) {
            if (!first) out.push_back(',');
            first = false;
            append_escaped(out, kv.first);
            out.push_back(':');
            dump_to(out, kv.second);
        }
        out.push_back('}');
    }
}

inline std::string dump(const Value& v) {
    std::string out;
    out.reserve(256);
    dump_to(out, v);
    return out;
}

class Parser {
    const std::string& s_;
    size_t i_ = 0;

    void skip_ws() {
        while (i_ < s_.size() && (s_[i_] == ' ' || s_[i_] == '\t' || s_[i_] == '\r' || s_[i_] == '\n')) ++i_;
    }
    char peek() {
        skip_ws();
        return i_ < s_.size() ? s_[i_] : '\0';
    }
    void append_utf8(std::string& out, uint32_t cp) {
        if (cp <= 0x7F) {
            out.push_back(static_cast<char>(cp));
        } else if (cp <= 0x7FF) {
            out.push_back(static_cast<char>(0xC0 | (cp >> 6)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else if (cp <= 0xFFFF) {
            out.push_back(static_cast<char>(0xE0 | (cp >> 12)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else {
            out.push_back(static_cast<char>(0xF0 | (cp >> 18)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 12) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            out.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        }
    }
    uint32_t parse_hex4() {
        if (i_ + 4 > s_.size()) throw std::runtime_error("truncated unicode escape");
        uint32_t v = 0;
        for (int k = 0; k < 4; ++k) {
            char c = s_[i_++];
            v <<= 4;
            if (c >= '0' && c <= '9') v |= (c - '0');
            else if (c >= 'a' && c <= 'f') v |= (10 + c - 'a');
            else if (c >= 'A' && c <= 'F') v |= (10 + c - 'A');
            else throw std::runtime_error("invalid hex escape");
        }
        return v;
    }
    std::string parse_string() {
        if (s_[i_] != '"') throw std::runtime_error("expected string");
        ++i_;
        std::string out;
        while (i_ < s_.size()) {
            char c = s_[i_++];
            if (c == '"') return out;
            if (c == '\\') {
                if (i_ >= s_.size()) throw std::runtime_error("truncated escape");
                char e = s_[i_++];
                switch (e) {
                    case '"': out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u': {
                        uint32_t cp = parse_hex4();
                        if (cp >= 0xD800 && cp <= 0xDBFF) {
                            if (i_ + 2 <= s_.size() && s_[i_] == '\\' && s_[i_ + 1] == 'u') {
                                i_ += 2;
                                uint32_t lo = parse_hex4();
                                if (lo >= 0xDC00 && lo <= 0xDFFF) {
                                    cp = 0x10000 + (((cp - 0xD800) << 10) | (lo - 0xDC00));
                                }
                            }
                        }
                        append_utf8(out, cp);
                        break;
                    }
                    default: throw std::runtime_error("unknown escape");
                }
            } else if (static_cast<unsigned char>(c) < 0x20) {
                throw std::runtime_error("control char in string");
            } else {
                out.push_back(c);
            }
        }
        throw std::runtime_error("unterminated string");
    }
    Value parse_number() {
        size_t start = i_;
        bool is_float = false;
        if (s_[i_] == '-') ++i_;
        if (i_ >= s_.size() || !std::isdigit(static_cast<unsigned char>(s_[i_])))
            throw std::runtime_error("invalid number");
        while (i_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[i_]))) ++i_;
        if (i_ < s_.size() && s_[i_] == '.') {
            is_float = true;
            ++i_;
            while (i_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[i_]))) ++i_;
        }
        if (i_ < s_.size() && (s_[i_] == 'e' || s_[i_] == 'E')) {
            is_float = true;
            ++i_;
            if (i_ < s_.size() && (s_[i_] == '+' || s_[i_] == '-')) ++i_;
            while (i_ < s_.size() && std::isdigit(static_cast<unsigned char>(s_[i_]))) ++i_;
        }
        std::string token = s_.substr(start, i_ - start);
        if (is_float) return Value(std::stod(token));
        return Value(static_cast<int64_t>(std::stoll(token)));
    }
    Value parse_value(int depth) {
        if (depth > 32) throw std::runtime_error("json depth exceeded");
        char c = peek();
        if (c == '"') return Value(parse_string());
        if (c == '{') {
            ++i_;
            Object obj;
            if (peek() == '}') { ++i_; return Value(std::move(obj)); }
            while (true) {
                if (peek() != '"') throw std::runtime_error("expected object key");
                std::string k = parse_string();
                if (peek() != ':') throw std::runtime_error("expected ':'");
                ++i_;
                obj[std::move(k)] = parse_value(depth + 1);
                char sep = peek();
                if (sep == '}') { ++i_; return Value(std::move(obj)); }
                if (sep != ',') throw std::runtime_error("expected ',' or '}'");
                ++i_;
            }
        }
        if (c == '[') {
            ++i_;
            Array arr;
            if (peek() == ']') { ++i_; return Value(std::move(arr)); }
            while (true) {
                arr.push_back(parse_value(depth + 1));
                char sep = peek();
                if (sep == ']') { ++i_; return Value(std::move(arr)); }
                if (sep != ',') throw std::runtime_error("expected ',' or ']'");
                ++i_;
            }
        }
        if (c == 't' && s_.compare(i_, 4, "true") == 0) { i_ += 4; return Value(true); }
        if (c == 'f' && s_.compare(i_, 5, "false") == 0) { i_ += 5; return Value(false); }
        if (c == 'n' && s_.compare(i_, 4, "null") == 0) { i_ += 4; return Value(nullptr); }
        if (c == '-' || std::isdigit(static_cast<unsigned char>(c))) return parse_number();
        throw std::runtime_error("unexpected token");
    }

public:
    explicit Parser(const std::string& s) : s_(s) {}
    Value parse() {
        Value v = parse_value(0);
        skip_ws();
        if (i_ != s_.size()) throw std::runtime_error("trailing characters");
        return v;
    }
};

inline Value parse(const std::string& s) {
    return Parser(s).parse();
}

}  // namespace jmin
