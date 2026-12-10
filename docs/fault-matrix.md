# 장애 행렬과 결과 장부 (아키텍처 기준 Q3)

제품 형태(묶음 → `install.sh` → 서비스)에서 장애를 하나씩 넣고 기대대로 되는지 본다. 돌리는 곳: `dev/e2e-product.sh` 「5f) 장애 행렬」(설계서 10.5).
장애는 코드 고리 없이 바깥에서 넣는다. e2e 는 아래 표의 **번호·상한**을 읽어 행마다 같은 이름의 시험을 돌리고, 표에 있는데 시험이 없거나
시험이 있는데 표에 없으면 실패한다(표 = 장부가 기준). 결과는 `<작업 폴더>/fault-results.tsv`(번호·결과·걸린 초)와 로그에 남는다.

| 번호 | 장애 | 넣는 법 | 기대 | 상한(s) | 결과 |
|---|---|---|---|---|---|
| F01 | 워커(replay) 죽음 | `kill -9` | process-manager 가 다시 띄움: 새 pid, `actual_state` running | 20 | PASS 3 s (WSL x86, 2026-12-09) |
| F02 | config-manager 죽음 | `kill -9` | process-manager 가 다시 띄움(새 pid) | 20 | PASS 2 s (WSL x86, 2026-12-09) |
| F03 | fault-manager 죽음 | `kill -9` | process-manager 가 다시 띄움(새 pid) | 20 | PASS 3 s (WSL x86, 2026-12-09) |
| F04 | mission-manager 죽음 | `kill -9` | process-manager 가 다시 띄움(새 pid) | 20 | PASS 2 s (WSL x86, 2026-12-09) |
| F05 | payload-manager 죽음 | `kill -9` | process-manager 가 다시 띄움(새 pid) | 20 | PASS 3 s (WSL x86, 2026-12-09) |
| F06 | record-manager 죽음 | `kill -9` | 다시 뜨고 기록이 이어짐(기록 줄 수가 늚) | 20 | PASS 3 s (WSL x86, 2026-12-09) |
| F07 | status-manager 죽음 | `kill -9` | process-manager 가 다시 띄움(새 pid) | 20 | PASS 2 s (WSL x86, 2026-12-09) |
| F08 | 게이트웨이 죽음 | `kill -9` | 시작 셸이 다시 띄움: `/health` 200, 같은 토큰으로 API | 30 | PASS 2 s (WSL x86, 2026-12-09) |
| F09 | process-manager 죽음 | `kill -9` | 시작 셸이 전부 내리고 끝남 → systemd(`Restart=always`, e2e 는 가짜 systemctl 이 대신 start)가 다시: `/health` 200, replay running | 60 | PASS 4 s (WSL x86, 2026-12-09) |
| F10 | record-manager 디스크 가득 | 기록 폴더가 있는 파일 시스템을 `fallocate` 로 채움(5 s) → 지움 | 그동안 record-manager 는 죽지 않음(같은 pid), REST 응답, 풀린 뒤 기록이 이어짐 | 30 | PASS 6 s (WSL x86, 1 GB loop 데이터 디스크, 2026-12-10) |
| F11 | record-manager 느림(멈춤) | `SIGSTOP` 5 s → `SIGCONT` | 그동안 REST 가 2 s 안에 답함(다른 쪽은 안 막힘), 풀린 뒤(또는 다시 뜬 뒤) 기록이 이어짐 | 30 | PASS 8 s (WSL x86, 2026-12-09) |
| F12 | 장비 재부팅 | 서비스 전부 내렸다 올림(`systemctl stop` → `start`) | `/health` 200, 같은 토큰(설정·로그인 유지), replay running, 기록에 새 `logger start` | 60 | PASS 4 s (WSL x86, 2026-12-09) |

- 상한: 장애를 넣은 뒤 기대가 모두 맞을 때까지의 시간. 넘으면 그 행은 FAIL.
- 재부팅(F12)은 boot_id 가 바뀌지 않는다(같은 부팅 안에서 서비스만 다시) — 기록 파일은 같은 부팅의 마지막 파일에 이어 쓴다.
- 디스크 가득(F10)은 기록 폴더가 있는 파일 시스템 전체를 잠깐 채운다(다른 프로세스도 쓰기가 실패할 수 있음 — 그게 실제 모습).
- 이 PC·WSL 처럼 디스크가 가상 디스크면 채운 만큼 호스트 드라이브가 찬다 → 돌리기 전에 작은 loop 파일 시스템을 데이터 폴더에 붙인다
  (`truncate -s 1G f.img && mkfs.ext4 -q f.img && mkdir -p /opt/e2e/data && mount -o loop f.img /opt/e2e/data`).
  그럴 수 없으면 `E2E_FAULT_SKIP="F10"` 으로 그 행을 건너뛴다.
- 「결과」 칸: 마지막으로 돌려 본 결과를 손으로 적는다(어디서·언제·PASS/FAIL·걸린 초). e2e 는 이 칸을 읽지 않는다.
