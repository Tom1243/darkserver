#ifndef DARKEDEN_SERVER_LANGUAGE_H
#define DARKEDEN_SERVER_LANGUAGE_H

#include <fstream>
#include <map>
#include <mutex>
#include <string>

// Each process initializes its table while loading StringPool, before serving clients.
namespace ServerLanguage {
inline std::map<std::string, std::string>& notices() {
    static std::map<std::string, std::string> values;
    return values;
}

// Native literal -> stable notice key, populated only by the selected language.
inline std::map<std::string, std::string>& literalKeys() {
    static std::map<std::string, std::string> keys;
    return keys;
}

inline void load(const std::string& home) {
    static std::once_flag initialized;
    std::call_once(initialized, [&home] {
        std::ifstream file((home + "/data/language/notices.tsv").c_str());
        std::map<std::string, std::string> values;
        std::map<std::string, std::string> keys;
        std::string line;
        while (std::getline(file, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            const auto tab = line.find('\t');
            if (tab == std::string::npos || !tab) continue;
            const auto alias = line.find('\t', tab + 1);
            const auto key = line.substr(0, tab);
            values[key] = line.substr(tab + 1, alias == std::string::npos ? alias : alias - tab - 1);
            if (alias != std::string::npos && alias + 1 < line.size())
                keys[line.substr(alias + 1)] = key;
        }
        notices().swap(values);
        literalKeys().swap(keys);
    });
}

// Legacy callers use printf. Only the three conversions used by this pack are
// supported. A translation can omit trailing arguments, but cannot reorder types.
inline std::string conversions(const std::string& value, bool strict) {
    std::string result;
    for (size_t i = 0; i < value.size(); ++i) {
        if (value[i] != '%') continue;
        char c = value[i + 1];
        if (c == '%') ++i;
        else if (c == 'd' || c == 's' || c == 'u') { result += c; ++i; }
        else if (strict) return "!";
    }
    return result;
}

inline const char* text(const std::string& key, const char* original) {
    auto found = notices().find(key);
    if (found == notices().end()) return original;
    const auto& translated = found->second;
    if (!original || translated.size() > 250) return original;
    // The old SQL hotfix reordered the types for these four IDs. The actual
    // callers still pass the native argument order, even on an upgraded DB.
    std::string signature;
    if (key == "GS.14") signature = "ds";
    else if (key == "GS.18") signature = "sd";
    else if (key == "GS.165") signature = "sssdds";
    else if (key == "GS.166") signature = "sdds";
    else signature = conversions(original, false);
    if (signature.find(conversions(translated, true)) != 0) return original;
    return translated.c_str();
}
inline const char* literal(const char* source) {
    const auto& keys = literalKeys();
    if (keys.empty()) return source;
    const auto found = keys.find(source);
    return found == keys.end() ? source : text(found->second, source);
}

}
#endif
