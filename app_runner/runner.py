#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gx-iptv 容器内调度器（不修改上游脚本，调用 /app/scripts 下的上游脚本完成任务）。

环境变量：
  OUTPUT_DIR          容器内输出目录，默认 /data
  HOST_OUTPUT_DIR     宿主机输出目录（用于日志打印完整本地路径），默认 /mnt/docker-data/gx-iptv
  EPG_INTERVAL_HOURS  EPG 刷新间隔（小时），默认 4
  CHANNELS_DAILY_HOUR 每天频道表 + 历史回看更新时间（北京时间小时，0-23），默认 8
  EPG_URL             可选，写入 m3u 的 url-tvg 值；留空则不写
  RUN_ON_START        容器启动后是否立即跑一轮完整任务，默认 1
"""
import glob
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
log = logging.getLogger("gx-runner")

APP_SCRIPTS = os.environ.get("APP_SCRIPTS_DIR", "/app/scripts")
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", "/data")
HOST_OUTPUT_DIR = os.environ.get("HOST_OUTPUT_DIR", "/mnt/docker-data/gx-iptv")
EPG_INTERVAL_HOURS = max(0.25, float(os.environ.get("EPG_INTERVAL_HOURS", "4")))
CHANNELS_DAILY_HOUR = int(os.environ.get("CHANNELS_DAILY_HOUR", "8"))
EPG_URL = os.environ.get("EPG_URL", "").strip()
RUN_ON_START = os.environ.get("RUN_ON_START", "1") == "1"
EXTRA_OUTPUT_DIR = os.environ.get("EXTRA_OUTPUT_DIR", "").strip()
PUBLIC_BASE_URL = (os.environ.get("PUBLIC_BASE_URL", "") or "http://192.168.1.81:8899/gx-iptv").strip().rstrip("/")

WORK_DIR = os.environ.get("WORK_DIR", "/tmp/gx-work")
CACHE_DIR = os.path.join(OUTPUT_DIR, ".cache")
EPG_PAST_CACHE = os.path.join(CACHE_DIR, "epg-past.xml")


def now_cst():
    return datetime.now(CST)


def host_path(filename):
    return os.path.join(HOST_OUTPUT_DIR, filename)


def cleanup_workdir():
    """每次任务前后清理临时工作目录，保证容器内不残留中间产物或历史副本。"""
    shutil.rmtree(WORK_DIR, ignore_errors=True)


def prepare_workdir():
    # 先彻底清空上次任务的工作目录，只放本轮所需脚本和最新缓存
    cleanup_workdir()
    os.makedirs(WORK_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)
    for p in glob.glob(os.path.join(APP_SCRIPTS, "*.py")):
        shutil.copy2(p, os.path.join(WORK_DIR, os.path.basename(p)))
    # generate_epg.py 固定读取“脚本所在目录”下的 epg-past.xml
    if os.path.exists(EPG_PAST_CACHE):
        shutil.copy2(EPG_PAST_CACHE, os.path.join(WORK_DIR, "epg-past.xml"))


def run_py(script, args, timeout=480):
    """在 WORK_DIR 下运行上游脚本，实时转发输出，返回是否成功。"""
    cmd = [sys.executable, script] + list(args)
    log.info("执行: %s (cwd=%s)", " ".join(cmd), WORK_DIR)
    start = time.time()
    proc = subprocess.Popen(
        cmd, cwd=WORK_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1, errors="replace",
    )

    def reader():
        for line in proc.stdout:
            log.info("[上游] %s", line.rstrip("\r\n"))

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    timed_out = False
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        rc = -9
    t.join(timeout=5)
    cost = int(time.time() - start)
    if timed_out:
        log.error("脚本执行超时（%d 秒）已终止: %s", timeout, script)
        return False
    log.info("脚本结束 rc=%d 耗时 %d 秒: %s", rc, cost, script)
    return rc == 0


def atomic_publish(src, dst_name):
    """固定文件名覆盖写入（不生成任何日期/历史副本），失败时清理 .tmp。"""
    dst = os.path.join(OUTPUT_DIR, dst_name)
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    tmp = dst + ".tmp"
    try:
        shutil.copy2(src, tmp)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise

    # 可选：同步一份到 HTTP 静态目录（如 8899 子目录），固定文件名覆盖，只保留最新一份
    if EXTRA_OUTPUT_DIR:
        try:
            os.makedirs(EXTRA_OUTPUT_DIR, exist_ok=True)
            extra_dst = os.path.join(EXTRA_OUTPUT_DIR, dst_name)
            tmp2 = extra_dst + ".tmp"
            try:
                shutil.copy2(dst, tmp2)
                os.chmod(tmp2, 0o644)
                os.replace(tmp2, extra_dst)
            except Exception:
                if os.path.exists(tmp2):
                    try:
                        os.remove(tmp2)
                    except OSError:
                        pass
                raise
            log.info("已同步到 HTTP 目录（容器内）: %s", extra_dst)
        except Exception as exc:
            log.warning("同步到 EXTRA_OUTPUT_DIR 失败（不影响主输出文件）: %s", exc)
    return dst


def count_xml_programs(path):
    try:
        root = ET.parse(path).getroot()
        progs = root.findall("programme")
        channels = root.findall("channel")
        return len(channels), len(progs)
    except Exception as exc:
        log.warning("解析 epg.xml 失败: %s", exc)
        return 0, 0


def log_result(title, ok, files, extra=""):
    log.info("=" * 64)
    log.info("%s | 结果: %s", title, "成功" if ok else "失败（保留旧文件或部分更新）")
    if extra:
        log.info("摘要: %s", extra)
    for f in files:
        if os.path.exists(f):
            size_kb = os.path.getsize(f) / 1024.0
            fname = os.path.basename(f)
            log.info("已生成文件（容器路径）: %s (%.1f KB)", f, size_kb)
            log.info("本地完整路径（宿主机）: %s", host_path(fname))
        else:
            log.info("文件未生成: %s（宿主机预期路径: %s）", f, host_path(os.path.basename(f)))
    log.info("下次任务时间将按调度间隔自动安排（北京时间当前 %s）", now_cst().strftime("%Y-%m-%d %H:%M:%S"))
    log.info("M3U 频道表订阅链接: %s/channels.m3u", PUBLIC_BASE_URL)
    log.info("EPG 节目单订阅链接: %s/epg.xml", PUBLIC_BASE_URL)
    log.info("=" * 64)


def update_channels():
    prepare_workdir()
    log.info("开始频道表与历史回看更新 ...")

    # 1. 历史回看节目（失败不阻塞，沿用旧缓存）
    if run_py("build_past.py", ["--days", "3", "--out", "epg-past.xml"], timeout=360):
        past_in_work = os.path.join(WORK_DIR, "epg-past.xml")
        if os.path.exists(past_in_work):
            shutil.copy2(past_in_work, EPG_PAST_CACHE)
            log.info("历史回看缓存已更新: %s", host_path(".cache/epg-past.xml"))
    else:
        log.warning("历史回看 build_past.py 未成功，沿用已有缓存（如有）")

    # 2. 频道表
    args = ["--skip-epg", "--min-channels", "20", "--out-dir", WORK_DIR]
    if EPG_URL:
        args += ["--epg-url", EPG_URL]
    if not run_py("generate.py", args, timeout=180):
        log.error("generate.py 失败，本次频道表任务终止")
        return False

    m3u_work = os.path.join(WORK_DIR, "channels.m3u")
    # 与上游 GitHub Actions 一致的分组精简（对短分组幂等）
    text = open(m3u_work, "r", encoding="utf-8").read()
    text = (text.replace("卫视（含中国港澳台）", "卫视")
                .replace("广西本地", "本地")
                .replace("特色频道（其他台）", "特色"))
    with open(m3u_work, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)

    # 3. 补 7 天回看参数
    run_py("add_catchup.py", ["channels.m3u"], timeout=60)
    m3u_out = atomic_publish(m3u_work, "channels.m3u")

    # 4. 同步刷新当天 EPG（合并历史回看）
    epg_ok = run_epg_inner()

    extinf_count = text.count("#EXTINF:")
    log_result("频道表 + 节目单任务", epg_ok, [m3u_out, os.path.join(OUTPUT_DIR, "epg.xml")],
               extra=f"频道条目 {extinf_count} 条；已附加 7 天 TVOD 回看参数")
    return epg_ok


def run_epg_inner():
    prepare_workdir()
    ok = run_py("generate_epg.py", [], timeout=480)
    src = os.path.join(WORK_DIR, "epg.xml")
    if not ok or not os.path.exists(src):
        log.error("EPG 生成失败，保留旧 epg.xml")
        return False
    ch_cnt, prog_cnt = count_xml_programs(src)
    if prog_cnt == 0:
        log.error("生成的 epg.xml 没有 programme 条目，拒绝覆盖旧文件")
        return False
    dst = atomic_publish(src, "epg.xml")
    log.info("EPG 校验通过：%d 个频道节点，%d 条节目，已写入 %s", ch_cnt, prog_cnt, dst)
    return True


def update_epg_only():
    if not os.path.exists(os.path.join(OUTPUT_DIR, "channels.m3u")):
        log.info("输出目录尚无 channels.m3u，转为执行完整任务")
        return update_channels()
    log.info("开始定时 EPG 刷新 ...")
    ok = run_epg_inner()
    log_result("定时 EPG 刷新任务", ok, [os.path.join(OUTPUT_DIR, "epg.xml")],
               extra="仅刷新 epg.xml，频道表 channels.m3u 保持不变")
    return ok


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(message)s", force=True)
    log.info("gx-iptv 调度器启动 | 输出目录(容器)=%s 输出目录(宿主机)=%s", OUTPUT_DIR, HOST_OUTPUT_DIR)
    log.info("调度规则: 启动跑一轮=%s；每天北京时间 %02d:00 更新频道表+历史回看；每 %.2f 小时刷新 EPG",
             RUN_ON_START, CHANNELS_DAILY_HOUR, EPG_INTERVAL_HOURS)

    last_channels_date = None
    next_epg_ts = time.time() + EPG_INTERVAL_HOURS * 3600

    if RUN_ON_START or not os.path.exists(os.path.join(OUTPUT_DIR, "channels.m3u")):
        try:
            update_channels()
        finally:
            cleanup_workdir()
        last_channels_date = now_cst().strftime("%Y-%m-%d")
        next_epg_ts = time.time() + EPG_INTERVAL_HOURS * 3600
        log.info("下次 EPG 刷新预计时间: %s", datetime.fromtimestamp(next_epg_ts, CST).strftime("%Y-%m-%d %H:%M:%S"))

    while True:
        time.sleep(30)
        now = now_cst()
        today = now.strftime("%Y-%m-%d")
        # 每天 CHANNELS_DAILY_HOUR 点那一小时内触发一次频道表任务
        if now.hour == CHANNELS_DAILY_HOUR and last_channels_date != today:
            log.info("到达每日频道表更新时间（%02d:00 北京时间）", CHANNELS_DAILY_HOUR)
            try:
                update_channels()
            finally:
                cleanup_workdir()
            last_channels_date = today
            next_epg_ts = time.time() + EPG_INTERVAL_HOURS * 3600
        elif time.time() >= next_epg_ts:
            try:
                update_epg_only()
            finally:
                cleanup_workdir()
            next_epg_ts = time.time() + EPG_INTERVAL_HOURS * 3600
            log.info("下次 EPG 刷新预计时间: %s",
                     datetime.fromtimestamp(next_epg_ts, CST).strftime("%Y-%m-%d %H:%M:%S"))


if __name__ == "__main__":
    main()
