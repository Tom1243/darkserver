#ifndef DARKEDEN_GDR_LAIR_MESSAGES_H
#define DARKEDEN_GDR_LAIR_MESSAGES_H

#include <fstream>
#include <string>

// Read on announcement so installing/restoring a language takes effect without
// replacing the server process. Keep the historical bytes as a missing-file fallback.
struct GDRLairMessages {
    std::string minutes = "%d롸빈,쉥밑균훑댐흩契묵흙왯.";
    std::string console = "질드레 레어 닫습니다.";
    std::string closed = "훑댐흩契묵綠밑균.";

    static GDRLairMessages load(const std::string& home) {
        std::ifstream in((home + "/data/language/gdr-lair.txt").c_str(), std::ios::binary);
        GDRLairMessages value;
        for (std::string* line : {&value.minutes, &value.console, &value.closed}) {
            if (!std::getline(in, *line)) return GDRLairMessages();
            if (!line->empty() && line->back() == '\r') line->pop_back();
            if (line->empty() || line->size() > 240 || line->find('\0') != std::string::npos)
                return GDRLairMessages();
        }
        if (value.minutes.find("%d") == std::string::npos ||
            value.minutes.find("%d") != value.minutes.rfind("%d") ||
            in.peek() != std::char_traits<char>::eof()) return GDRLairMessages();
        return value;
    }

    std::string countdown(int count) const {
        std::string result = minutes;
        return result.replace(result.find("%d"), 2, std::to_string(count));
    }
};

#endif
