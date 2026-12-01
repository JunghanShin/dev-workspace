#include "replies.hpp"

namespace gw {

Reply json_reply(int status, const Json& body) {
    Reply r;
    r.status = status;
    r.body = py_dumps(body);
    r.ctype = "application/json; charset=utf-8";
    return r;
}

// 운용 모드에서 막을 때(docs/command-path.md 3장): 403 + need
Reply json_error(int status, const std::string& code, const std::string& message) {
    return json_reply(status, Json{{"error", {{"code", code}, {"message", message}}}});
}

Reply development_required() {
    Json o = Json::object();
    o["error"] = Json{{"code", "forbidden"}, {"message", "development mode required"}};
    o["need"] = "development";
    return json_reply(403, o);
}

// 값으로 돌려준다(기본값이 임시 객체여도 안전하게)
Json get_or(const Json& obj, const char* key, const Json& dflt) {
    if (!obj.is_object()) return dflt;
    auto it = obj.find(key);
    return it == obj.end() ? dflt : *it;
}

Json mode_json(const Gateway::Mode& m) {
    Json o = Json::object();
    o["mode"] = m.mode;
    o["since"] = m.since.empty() ? Json(nullptr) : Json(m.since);
    o["by"] = m.by.empty() ? Json(nullptr) : Json(m.by);
    o["fixed"] = true;  // 바꾸는 길 없음(docs/modes.md)
    return o;
}

std::string secure_flag(const RequestView& rq) {  // X-Forwarded-Proto 는 nginx 가 $scheme 로 덮어쓴다
    return rq.header && rq.header("X-Forwarded-Proto") == "https" ? "; Secure" : "";
}

bool nginx_key(const std::string& k) {
    return k == "WORKSPACE_HTTPS" || k == "WORKSPACE_HTTPS_PORT" || k == "WORKSPACE_HTTPS_CERT" ||
           k == "WORKSPACE_HTTPS_KEY" || k == "WORKSPACE_HTTP_REDIRECT";
}

}  // namespace gw
