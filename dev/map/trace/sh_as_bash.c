/* 통로 실행 기록(dev/map): 컨테이너의 /bin/sh 자리에 두는 감싸개. #!/bin/sh 스크립트(dash)를 bash 로 돌려 BASH_ENV 셸 기록기
 * (trace/chansh/bash_env.sh)가 환경 변수 읽기를 보게 한다. bash 를 sh 이름으로 띄우면 POSIX 판이라 BASH_ENV 를 안 읽으므로
 * argv[0] 을 bash 로 바꿔 띄운다. 시험 컨테이너 안에서만(원래 dash 는 /bin/sh.dash 로 옮겨 둠, linux/chan_sh_run.sh).     */
#include <unistd.h>

int main(int argc, char** argv) {
    (void)argc;
    argv[0] = "bash";
    execv("/bin/bash", argv);
    return 127;
}
