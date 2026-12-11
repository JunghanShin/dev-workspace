// 경로 글 다루기(Python os.path.normpath와 같은 결과). supervisor.cpp에서 떼어 냄(파일 크기 기준 A19)
#include <string>
#include <vector>

#include "supervisor.hpp"

namespace pm {

std::string normpath(const std::string& path) {
    if (path.empty()) return ".";
    const bool abs = path[0] == '/';
    std::vector<std::string> parts;
    size_t i = 0;
    while (i <= path.size()) {
        size_t j = path.find('/', i);
        if (j == std::string::npos) j = path.size();
        const std::string seg = path.substr(i, j - i);
        if (seg.empty() || seg == ".") {
        } else if (seg == "..") {
            if (!parts.empty() && parts.back() != "..") parts.pop_back();
            else if (!abs) parts.push_back("..");
        } else {
            parts.push_back(seg);
        }
        i = j + 1;
    }
    std::string out = abs ? "/" : "";
    for (size_t k = 0; k < parts.size(); ++k) out += (k ? "/" : "") + parts[k];
    return out.empty() ? "." : out;
}

}  // namespace pm
