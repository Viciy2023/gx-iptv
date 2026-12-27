# gx-iptv（广西移动 IPTV 频道源 + EPG 自动构建）

本仓库复制自上游 [`sosshal/gx-iptv`](https://github.com/sosshal/gx-iptv)，并增加了：

1. **上游脚本自动监测同步**：每小时检查一次上游 `main`（`.github/workflows/sync-upstream.yml`）。
   - 只同步上游根目录 `*.py` 脚本和上游 workflows（存到 `upstream-workflows/` 仅作留档）。
   - **忽略**上游生成的数据文件（`channels.m3u`、`epg.xml`、`epg-past.xml` 等），避免每 10 分钟触发一次。
   - 检测到脚本变动自动提交到 `main`，并自动触发 Docker 镜像构建。
   - 上游官方 workflows **故意不放进 `.github/workflows/`**，防止其“每 10 分钟自触发”逻辑在本仓库空跑。

2. **容器化本地部署**（Dockerfile + `app_runner/runner.py`）：
   - 上游脚本原样打包在 `/app/scripts/`，运行期复制到临时工作目录执行，不修改上游源码。
   - 最终产物只写到容器 `/data`（对应宿主机 `/mnt/docker-data/gx-iptv`）：
     - `channels.m3u`（含分组精简与 7 天 TVOD 回看参数）
     - `epg.xml`（当天节目：112114 > 电视猫 > 移动官方；合并近 3 天历史节目）
     - `.cache/epg-past.xml`（历史节目缓存，勿手动删）
   - 每次任务完成在容器日志（`docker logs gx-iptv`）打印**宿主机完整本地路径**。

## 镜像地址

`ghcr.io/viciy2023/gx-iptv:latest`（多架构：`linux/amd64`、`linux/arm64`）

## 本地 Docker Compose 部署

```bash
docker compose pull
docker compose up -d
docker logs -f gx-iptv
```

## 调度环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `HOST_OUTPUT_DIR` | `/mnt/docker-data/gx-iptv` | 日志里打印的宿主机完整路径前缀 |
| `EPG_INTERVAL_HOURS` | `4` | EPG 刷新间隔（小时），支持小数 |
| `CHANNELS_DAILY_HOUR` | `8` | 每天更新频道表 + 历史回看的北京时间小时（0-23） |
| `EPG_URL` | 空 | 写入 m3u 头部 `# url-tvg` 的值，留空则不写 |
| `RUN_ON_START` | `1` | 容器启动后是否立即执行一轮完整任务 |

## 免责声明

仅用于个人家庭学习研究。直播流属于运营商内网资源（仅限广西移动宽带网络播放），请勿商用或二次分发。
