# interface/：只由 role1 修改

- 本目录是接口一（`pd_diag/v1`），对应 test-glm53 采集进程（proxy 机器，端口 9300）与监控机入库进程之间的接口。
- 本目录只由 role1 修改；接口变更规则见 `README.md` 第 4 节。
- 入库一侧的改动做在 `../panel2-v4/`。其余见根目录 `AGENTS.md`。
