// 게이트웨이 응답 모양 도우미(server.cpp 에서 뗌): JSON 응답·오류·개발 모드 필요·안전한 칸 읽기·모드 칸·쿠키 Secure·nginx 설정 칸
#pragma once

#include <string>

#include "httplib/httplib.h"
#include "server.hpp"

namespace gw {

Reply json_reply(int status, const Json& body);
Reply json_error(int status, const std::string& code, const std::string& message);
Reply development_required();                                   // 운용 모드에서 막을 때(docs/command-path.md 3장): 403 + need
Json get_or(const Json& obj, const char* key, const Json& dflt);  // 값으로 돌려준다(기본값이 임시 객체여도 안전)
Json mode_json(const Gateway::Mode& m);
std::string secure_flag(const RequestView& rq);  // 쿠키 "; Secure": 앞의 nginx 가 HTTPS 로 받았다고 알려 줄 때만
bool nginx_key(const std::string& k);
// 파일 답(Reply::Kind::File). accel_prefix 가 있으면(nginx 가 X-Accel-Bundles 로 알림) X-Accel-Redirect 로 넘겨 nginx 가 직접
// 내준다 — 큰 묶음이 게이트웨이 HTTP 스레드를 지나지 않게(기준 B2). 없으면 1 MiB 조각으로
void serve_file(httplib::Response& res, const Reply& r, const std::string& accel_prefix);            // nginx 쪽이 쓰는 설정 칸(바꾸면 apply.sh 로 다시 만들어 읽음, docs/live-settings.md)

}  // namespace gw
