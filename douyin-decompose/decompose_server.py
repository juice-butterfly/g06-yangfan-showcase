#!/usr/bin/env python3
"""
G06 抖音「抓取 + 拆解 + 看板」一体页（零额外依赖，仅用标准库）

为什么需要它：
  auto_decompose.py 只能命令行跑，看板只能看。这个服务把两者合成一个本地网页：
    打开 http://localhost:8710 → 顶部填链接/选表 → 点「开始抓取并拆解」
    → 页面内实时滚动日志 → 跑完自动重算看板 → 下方实时看到新拆解卡。

用法：
    python decompose_server.py                # 默认 8710 端口，自动打开浏览器
    python decompose_server.py --port 8800    # 指定端口
    python decompose_server.py --no-browser   # 不自动开浏览器

说明：
  - 只监听 127.0.0.1，不对外网暴露。
  - 同一时间只允许一个抓取任务，重复点击会被拒绝。
  - 页面本身仍是由 aggregate_patterns.render_html 生成的单文件看板，
    只是在最前面插入了「00 抓取与拆解」面板，因此视觉与静态看板完全一致。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent.parent
sys.path.insert(0, str(ROOT))

import aggregate_patterns as ap  # noqa: E402

CARDS_DIR = ROOT / "cards"
UI_LINKS = ROOT / "_ui_links.txt"
UPLOAD_DIR = ROOT / "_uploads"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv"}


def _count_videos(d: Path) -> int:
    return sum(1 for f in d.rglob("*") if f.is_file() and f.suffix.lower() in VIDEO_EXT)


def scan_material_dirs() -> list[dict]:
    """扫描工作区里可直接用于「本地目录重跑」的素材目录（含 mp4 数量）。

    规则：若某个根目录下已有「装着视频的子目录」，就列出子目录而不是根目录本身，
    避免父目录与子目录重复计数（例如 02_视频素材 与其下 5 个孩子）。
    """
    roots = [
        WORKSPACE / "双组群资料" / "02_视频素材",
        WORKSPACE / "双组群资料",
        WORKSPACE / "G06_样本",
    ]
    found: list[dict] = []
    seen: set[str] = set()

    def add(d: Path, n: int) -> None:
        key = str(d.resolve())
        if key in seen or n == 0:
            return
        # 已有更细的子目录被收录时，跳过父目录，避免「02_视频素材 62 个」与 5 个孩子重复
        if any(p.startswith(key + os.sep) for p in seen):
            return
        seen.add(key)
        found.append({"name": d.name, "path": key, "videos": n})

    for root in roots:
        if not root.is_dir():
            continue
        children = [(d, _count_videos(d)) for d in sorted(p for p in root.iterdir() if p.is_dir())]
        children = [(d, n) for d, n in children if n > 0]
        if children:
            for d, n in children:
                add(d, n)
        else:
            add(root, _count_videos(root))
    return found


# ---------------------------------------------------------------- 任务管理

class Job:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.lines: list[str] = []
        self.running = False
        self.exit_code: int | None = None
        self.started_at = 0.0

    def start(self, cmd: list[str], env: dict | None = None) -> bool:
        with self.lock:
            if self.running:
                return False
            self.lines = []
            self.running = True
            self.exit_code = None
            self.started_at = time.time()
        self.proc = subprocess.Popen(
            cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1, env=env,
        )
        threading.Thread(target=self._pump, daemon=True).start()
        return True

    def _pump(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            with self.lock:
                self.lines.append(line.rstrip("\n"))
        code = self.proc.wait()
        if code == 0:
            # 任务成功后顺手刷新静态报告，保证磁盘上的 breakdown_report.html 也是新的
            with self.lock:
                self.lines.append(">>> 正在重算看板…")
            r = subprocess.run(
                [sys.executable, str(ROOT / "aggregate_patterns.py")],
                cwd=str(ROOT), capture_output=True, text=True,
                encoding="utf-8", errors="replace",
            )
            with self.lock:
                for ln in (r.stdout or "").splitlines():
                    self.lines.append("    " + ln)
                if r.returncode != 0:
                    code = r.returncode
        with self.lock:
            self.running = False
            self.exit_code = code

    def snapshot(self, since: int = 0) -> dict:
        with self.lock:
            return {
                "running": self.running,
                "exit": self.exit_code,
                "lines": self.lines[since:],
                "total": len(self.lines),
                "elapsed": round(time.time() - self.started_at) if self.started_at else 0,
            }


JOB = Job()


# ---------------------------------------------------------------- 页面面板

PANEL = """
<section class="sec act" id="sec-00">
  <div class="sec-head">
    <span class="sec-no">00</span><h2>抓取与拆解</h2>
    <p class="sec-concl">粘贴抖音分享链接，或选择飞瓜/蝉妈妈导出表；跑完自动重算下方看板。</p>
  </div>
  <form class="act-form" id="actForm">
    <div class="act-grid">
      <div class="f-item"><label for="actMode">数据来源</label>
        <select id="actMode">
          <option value="links">路径 B：抖音分享链接（零成本）</option>
          <option value="csv">路径 A：飞瓜 / 蝉妈妈导出表</option>
          <option value="local">本地视频目录重跑</option>
        </select></div>
      <div class="f-item"><label for="actLimit">本次最多处理条数</label>
        <input id="actLimit" type="number" min="1" max="50" value="5"></div>
      <div class="f-item"><label for="actEnrich">视觉提炼</label>
        <select id="actEnrich">
          <option value="auto">auto（有 Key 用豆包）</option>
          <option value="doubao">doubao</option>
          <option value="export">export（只出 Prompt）</option>
          <option value="skip">skip（跳过）</option>
        </select></div>
    </div>
    <div class="f-item act-wide" id="wrapLinks">
      <label for="actLinks">抖音分享链接（每行一条，支持 v.douyin.com 短链）</label>
      <textarea id="actLinks" rows="4" placeholder="https://v.douyin.com/xxxxxxx/&#10;https://www.douyin.com/video/7xxxxxxxxxxxxxxxx"></textarea>
    </div>
    <div class="act-wide" id="wrapCsv" hidden>
      <label for="actFile">上传飞瓜 / 蝉妈妈导出表（.csv / .xlsx）</label>
      <input id="actFile" type="file" accept=".csv,.xlsx,.xls">
      <input id="actCsvPath" placeholder="或直接粘贴本机绝对路径，例如 D:\\...\\飞瓜导出.xlsx">
    </div>
    <div class="act-wide" id="wrapLocal" hidden>
      <label for="actDir">选择素材目录（自动扫描工作区）</label>
      <select id="actDir"></select>
      <input id="actLocalPath" placeholder="或直接粘贴视频目录绝对路径">
    </div>
    <div class="act-wide">
      <label for="actKey">豆包 ARK API Key（可选，仅本次运行使用，不写入磁盘）</label>
      <input id="actKey" type="password" autocomplete="off"
             placeholder="留空则按 auto：有环境变量走豆包，没有则只导出 Prompt">
    </div>
    <div class="act-tools">
      <label class="act-chk"><input type="checkbox" id="actForce"> 强制重跑已拆样本</label>
      <label class="act-chk"><input type="checkbox" id="actDry"> 仅演练（不下载）</label>
      <button class="btn" id="actRun" type="submit">开始抓取并拆解</button>
      <button class="link" id="actRefresh" type="button">只刷新看板</button>
      <span class="muted" id="actHint"></span>
    </div>
  </form>
  <div class="act-log" id="actLogWrap" hidden>
    <div class="act-log-head"><b>运行日志</b><span class="muted num" id="actState"></span></div>
    <pre id="actLog"></pre>
  </div>
</section>
<style>
.act-form{padding:var(--sp-4);background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card)}
.act-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:var(--sp-3);margin-bottom:var(--sp-3)}
@media (max-width:768px){.act-grid{grid-template-columns:1fr}}
.act-wide{display:flex;flex-direction:column;gap:var(--sp-1);margin-bottom:var(--sp-3)}
.act-wide label{font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;color:var(--ink-3)}
.act-wide textarea,.act-wide input{width:100%;padding:var(--sp-3);border:1px solid var(--line);border-radius:var(--r-ctl);background:var(--surface);color:var(--ink);font:400 13px/1.6 var(--font-body)}
.act-wide textarea{resize:vertical;min-height:92px}
.act-wide input[type=file]{padding:var(--sp-2);font-size:12.5px;background:var(--surface-2)}
.act-wide input[type=file]::file-selector-button{margin-right:var(--sp-3);padding:6px 14px;border:0;border-radius:var(--r-ctl);background:var(--accent);color:#fff;font:600 12.5px/1 var(--font-body);cursor:pointer}
.act-wide select{height:40px;padding:0 var(--sp-3);border:1px solid var(--line);border-radius:var(--r-ctl);background:var(--surface);color:var(--ink);font:400 13px/1 var(--font-body)}
.act-wide textarea:hover,.act-wide input:hover{border-color:var(--line-strong)}
.act-tools{display:flex;align-items:center;gap:var(--sp-4);flex-wrap:wrap}
.act-chk{display:inline-flex;align-items:center;gap:var(--sp-2);font-size:12.5px;color:var(--ink-2);cursor:pointer}
.act-chk input{width:16px;height:16px;accent-color:var(--accent)}
.act-log{margin-top:var(--sp-4);background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);overflow:hidden}
.act-log[hidden]{display:none}
.act-log-head{display:flex;justify-content:space-between;align-items:baseline;gap:var(--sp-3);padding:var(--sp-3) var(--sp-4);background:var(--surface-2);border-bottom:1px solid var(--line);font-size:12.5px}
.act-log pre{margin:0;max-height:320px;overflow:auto;padding:var(--sp-4);font:400 12.5px/1.6 ui-monospace,Consolas,monospace;color:var(--ink);white-space:pre-wrap;word-break:break-all}
.act-log pre::-webkit-scrollbar{width:8px;height:8px}
.act-log pre::-webkit-scrollbar-thumb{background:var(--line-strong);border-radius:999px}
</style>
<script>
(function(){
  var q=function(id){return document.getElementById(id);};
  var mode=q('actMode'),wrapLinks=q('wrapLinks'),wrapCsv=q('wrapCsv'),wrapLocal=q('wrapLocal'),
      links=q('actLinks'),file=q('actFile'),csvPath=q('actCsvPath'),dirSel=q('actDir'),
      localPath=q('actLocalPath'),limit=q('actLimit'),enrich=q('actEnrich'),apiKey=q('actKey'),
      force=q('actForce'),dry=q('actDry'),runBtn=q('actRun'),refreshBtn=q('actRefresh'),
      wrap=q('actLogWrap'),pre=q('actLog'),state=q('actState'),hint=q('actHint');
  var cursor=0,polling=null;

  // 载入工作区里可直接重跑的素材目录（双组群资料等）
  fetch('/api/dirs').then(function(r){return r.json();}).then(function(d){
    var opts='<option value="">（先选目录，或在下方粘贴路径）</option>';
    (d.dirs||[]).forEach(function(x){
      opts+='<option value="'+String(x.path).replace(/"/g,'&quot;')+'">'+
            x.name+'（'+x.videos+' 个视频）</option>';
    });
    dirSel.innerHTML=opts;
  }).catch(function(){});

  function syncMode(){
    var m=mode.value;
    wrapLinks.hidden = m!=='links';
    wrapCsv.hidden   = m!=='csv';
    wrapLocal.hidden = m!=='local';
  }
  mode.addEventListener('change',syncMode); syncMode();

  function renderState(s){
    if(s.running){state.textContent='运行中 · 已 '+s.elapsed+' 秒';}
    else if(s.exit===0){state.textContent='已完成 · 用时 '+s.elapsed+' 秒，下方看板已更新';}
    else if(s.exit===null){state.textContent='待开始';}
    else{state.textContent='失败 · 退出码 '+s.exit;}
  }
  function append(lines){
    if(!lines.length)return;
    pre.textContent += lines.join('\\n') + '\\n';
    pre.scrollTop = pre.scrollHeight;
  }
  function poll(){
    fetch('/api/status?since='+cursor).then(function(r){return r.json();}).then(function(s){
      append(s.lines);
      cursor=s.total;
      renderState(s);
      if(s.running){polling=setTimeout(poll,700);}
      else{
        runBtn.disabled=false; refreshBtn.disabled=false;
        if(s.exit===0){hint.textContent='已刷新，可滚动到下方查看新样本';}
        else if(s.exit!==null){hint.textContent='请查看日志中的报错行';}
      }
    }).catch(function(){polling=setTimeout(poll,1500);});
  }
  function beginRun(body){
    hint.textContent='提交中…';
    fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)}).then(function(r){return r.json();}).then(function(r){
      if(!r.ok){hint.textContent=r.error||'启动失败';runBtn.disabled=false;refreshBtn.disabled=false;return;}
      cursor=0; pre.textContent=''; wrap.hidden=false; hint.textContent='';
      poll();
    }).catch(function(err){hint.textContent='请求失败：'+err;runBtn.disabled=false;refreshBtn.disabled=false;});
  }
  function uploadAndRun(body){
    var f=file.files[0];
    hint.textContent='正在上传表格…';
    var fd=new FormData(); fd.append('file',f);
    fetch('/api/upload',{method:'POST',body:fd}).then(function(r){return r.json();}).then(function(r){
      if(!r.ok){hint.textContent=r.error||'上传失败';runBtn.disabled=false;refreshBtn.disabled=false;return;}
      body.path=r.path; hint.textContent='已上传：'+r.name;
      beginRun(body);
    }).catch(function(err){hint.textContent='上传失败：'+err;runBtn.disabled=false;refreshBtn.disabled=false;});
  }

  q('actForm').addEventListener('submit',function(e){
    e.preventDefault();
    var m=mode.value;
    var body={mode:m,limit:Number(limit.value)||5,enrich:enrich.value,
              force:force.checked,dry:dry.checked,links:links.value,
              api_key:apiKey.value.trim()};

    if(m==='links'){
      if(!links.value.trim()){hint.textContent='请先粘贴至少一条链接';return;}
    }else if(m==='csv'){
      if(!file.files[0] && !csvPath.value.trim()){hint.textContent='请选择文件或填写路径';return;}
      if(!file.files[0]) body.path=csvPath.value.trim();
    }else{
      body.path = localPath.value.trim() || dirSel.value;
      if(!body.path){hint.textContent='请选择素材目录或填写路径';return;}
    }

    runBtn.disabled=true; refreshBtn.disabled=true;
    if(m==='csv' && file.files[0]){ uploadAndRun(body); } else { beginRun(body); }
  });

  refreshBtn.addEventListener('click',function(){
    refreshBtn.disabled=true; hint.textContent='正在重算看板…';
    fetch('/api/refresh',{method:'POST'}).then(function(r){return r.json();}).then(function(r){
      hint.textContent = r.ok ? '已刷新，即将重新加载页面' : (r.error||'刷新失败');
      refreshBtn.disabled=false;
      if(r.ok){setTimeout(function(){location.reload();},800);}
    });
  });
})();
</script>
"""


def build_page(action_panel: str | None) -> str:
    cards = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(CARDS_DIR.glob("*.json"))]
    summary = ap.aggregate(cards, cards_dir=CARDS_DIR, embed_thumbs=True)
    return ap.render_html(summary, action_panel=action_panel or "")


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "G06Decompose/1.0"

    def log_message(self, fmt: str, *args) -> None:  # 静音访问日志
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self) -> None:
        if self.path.startswith("/api/status"):
            since = 0
            if "since=" in self.path:
                try:
                    since = int(self.path.split("since=")[1].split("&")[0])
                except ValueError:
                    since = 0
            self._json(JOB.snapshot(since))
            return
        if self.path.startswith("/api/dirs"):
            self._json({"dirs": scan_material_dirs()})
            return
        if self.path in ("/", "/index.html"):
            try:
                html = build_page(PANEL)
            except Exception as exc:  # 看板生成失败时给出可读错误
                msg = f"看板生成失败：{exc}"
                self._send(500, msg.encode("utf-8"), "text/plain; charset=utf-8")
                return
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            return
        if self.path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:
        if self.path == "/api/upload":
            self._handle_upload()
            return

        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            self._json({"ok": False, "error": "请求体不是合法 JSON"}, 400)
            return

        if self.path == "/api/run":
            self._handle_run(body)
            return
        if self.path == "/api/refresh":
            cmd = [sys.executable, str(ROOT / "aggregate_patterns.py")]
            code = subprocess.run(cmd, cwd=str(ROOT), capture_output=True).returncode
            self._json({"ok": code == 0, "error": None if code == 0 else f"重算失败，退出码 {code}"})
            return
        self._json({"ok": False, "error": "未知接口"}, 404)

    def _handle_upload(self) -> None:
        """解析 multipart/form-data（单文件），保存到 _uploads/ 并回传路径。"""
        ctype = self.headers.get("Content-Type") or ""
        if "boundary=" not in ctype:
            self._json({"ok": False, "error": "缺少 multipart 边界"}, 400)
            return
        boundary = ctype.split("boundary=", 1)[1].strip().strip('"').encode()
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)

        for part in body.split(b"--" + boundary):
            if b"filename=" not in part:
                continue
            head, _, data = part.partition(b"\r\n\r\n")
            fname = ""
            for line in head.decode("utf-8", "replace").splitlines():
                if "filename=" in line:
                    fname = line.split("filename=", 1)[1].strip().strip('"')
                    break
            if not fname:
                continue
            data = data.rstrip(b"\r\n").rstrip(b"--").rstrip(b"\r\n")
            UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
            safe = Path(fname).name
            dest = UPLOAD_DIR / safe
            dest.write_bytes(data)
            self._json({"ok": True, "path": str(dest), "name": safe, "bytes": len(data)})
            return
        self._json({"ok": False, "error": "没有收到文件"}, 400)

    def _handle_run(self, body: dict) -> None:
        mode = str(body.get("mode") or "links")
        limit = max(1, min(50, int(body.get("limit") or 5)))
        enrich = str(body.get("enrich") or "auto")
        dry = bool(body.get("dry"))
        api_key = str(body.get("api_key") or "").strip()

        cmd = [sys.executable, str(ROOT / "auto_decompose.py")]
        if mode == "links":
            links_raw = str(body.get("links") or "")
            urls = [ln.strip() for ln in links_raw.splitlines() if ln.strip() and not ln.strip().startswith("#")]
            if not urls:
                self._json({"ok": False, "error": "没有可用链接"}, 400)
                return
            UI_LINKS.write_text("\n".join(urls) + "\n", encoding="utf-8")
            cmd += ["--links", str(UI_LINKS)]
        else:
            target = Path(str(body.get("path") or "").strip().strip('"'))
            if not target.exists():
                self._json({"ok": False, "error": f"路径不存在：{target}"}, 400)
                return
            cmd += ["--csv", str(target)] if mode == "csv" else ["--local-dir", str(target)]

        cmd += ["--limit", str(limit), "--enrich", enrich]
        if body.get("force"):
            cmd.append("--force")
        if dry:
            cmd.append("--dry-run")

        # Key 只进子进程环境变量，不落盘、不进日志
        env = dict(os.environ)
        if api_key:
            env["ARK_API_KEY"] = api_key

        if not JOB.start(cmd, env=env):
            self._json({"ok": False, "error": "已有任务在运行，请等它结束"}, 409)
            return
        self._json({"ok": True, "key_used": bool(api_key)})


def main() -> None:
    parser = argparse.ArgumentParser(description="G06 抖音抓取+拆解+看板 一体页")
    parser.add_argument("--port", type=int, default=8710)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    addr = ("127.0.0.1", args.port)
    httpd = ThreadingHTTPServer(addr, Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"[G06] 一体页已启动：{url}")
    print("      抓取任务会复用 auto_decompose.py 的双路径链路；Ctrl+C 结束。")
    if not args.no_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[G06] 已停止。")


if __name__ == "__main__":
    main()
