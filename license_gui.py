# -*- coding: utf-8 -*-
"""授权码生成器（商家 GUI 版，pywebview）

直接调用当前授权服务的管理端接口签发授权码：
免费版 / 进阶版 399 元一年 / 企业版 1299 元一年，共 3 档。
设备码可留空（客户首台激活设备自动绑定），也可提前绑定。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import requests
import webview


def _base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _load_cfg():
    path = os.path.join(_base_dir(), "data", "config.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


CFG = _load_cfg()
DEFAULT_SERVER = (CFG.get("license_server_url") or "http://127.0.0.1:8790").rstrip("/")
DEFAULT_TOKEN = CFG.get("license_admin_token") or ""

HTML = """<!doctype html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>授权码生成器</title>
<style>
  * { margin:0; padding:0; box-sizing:border-box; }
  body { font-family:"Microsoft YaHei UI",sans-serif; background:#0f172a; color:#e2e8f0; padding:22px 26px 24px; }
  h1 { font-size:20px; color:#fff; margin-bottom:5px; }
  .sub { font-size:11.5px; color:#94a3b8; margin-bottom:14px; line-height:1.55; }
  .card { background:#1e293b; border:1px solid #2c3e55; border-radius:12px; padding:14px 16px; margin-bottom:12px; }
  label { display:block; font-size:12px; margin:8px 0 5px; color:#cbd5e1; }
  .opt { color:#94a3b8; font-size:10.5px; font-weight:400; }
  input { width:100%; background:#334155; color:#fff; border:1px solid #44536b; border-radius:8px;
          padding:9px 12px; font-size:13px; font-family:Consolas,monospace; }
  input:focus { outline:none; border-color:#3b82f6; }
  .tier { display:flex; gap:7px; margin:6px 0 2px; }
  .tier button { flex:0 0 auto; min-width:132px; border:1px solid #44536b; border-radius:8px; background:#273449; color:#cbd5e1;
                 padding:8px 20px; font-size:11.5px; cursor:pointer; font-family:inherit; }
  .tier button:hover { border-color:#60a5fa; color:#fff; }
  .tier button.on { background:#2563eb; border-color:#2563eb; color:#fff; font-weight:700; }
  .row-label { display:flex; align-items:center; gap:8px; font-size:12px; color:#e2e8f0; font-weight:700; margin-top:10px; }
  .row-label small { color:#94a3b8; font-size:10px; font-weight:400; }
  .grid2 { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
  .gen { width:100%; border:none; border-radius:9px; padding:12px 0; font-size:14px; font-weight:800;
         cursor:pointer; color:#fff; background:#2563eb; margin-top:4px; font-family:inherit; }
  .gen:hover { background:#1d4ed8; }
  .gen:disabled { opacity:.6; cursor:wait; }
  .res { font-size:12px; margin-top:8px; min-height:18px; color:#94a3b8; line-height:1.5; }
  .res.ok { color:#4ade80; } .res.bad { color:#f87171; }
  .codebox { display:none; margin-top:10px; background:#0b1220; border:1px solid #2b4a6b; border-radius:10px; padding:12px; }
  .code { color:#fbbf24; font-family:Consolas,monospace; font-size:19px; text-align:center; letter-spacing:1.5px; word-break:break-all; }
  .meta { margin-top:8px; font-size:11px; color:#94a3b8; text-align:center; line-height:1.65; }
  .copy { width:100%; border:none; border-radius:8px; padding:9px 0; font-size:12px; font-weight:700;
          cursor:pointer; color:#fff; background:#16a34a; margin-top:9px; font-family:inherit; }
  .tip { font-size:10px; color:#64748b; margin-top:7px; line-height:1.55; }
  .srv { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
  @media(max-width:560px){ .srv{grid-template-columns:1fr;} }
</style>
</head>
<body>
  <h1>授权码生成器</h1>
  <div class="sub">按版本直接签发授权码，生成后客户在软件里激活即可。设备码可留空。</div>

  <div class="card">
    <label>授权服务地址 <span class="opt">管理端接口</span></label>
    <div class="srv">
      <input id="server" placeholder="https://license.example.com" value="__SERVER__">
      <input id="token" placeholder="管理员令牌" value="__TOKEN__">
    </div>
    <div class="tip">默认读取本机 data/config.json；换电脑使用时可在这里手填服务地址与管理员令牌。</div>
  </div>

  <div class="card">
    <div class="row-label">免费版 <small>1 台设备 · 永久免费</small></div>
    <div class="tier" data-edition="free">
      <button data-plan="free">永久 · 1 台</button>
    </div>
    <div class="row-label">进阶版 <small>1 台设备 · 399 元/年</small></div>
    <div class="tier" data-edition="pro">
      <button data-plan="1y" class="on">1 年</button>
    </div>
    <div class="row-label">企业版 <small>6 台设备 · 1299 元/年</small></div>
    <div class="tier" data-edition="ent">
      <button data-plan="1y">1 年</button>
    </div>
    <label style="margin-top:12px">客户设备码 <span class="opt">可留空；留空则首台激活设备自动绑定</span></label>
    <input id="mid" maxlength="16" placeholder="如 SZPMG6EGHHHB" autocomplete="off">
    <label>备注 <span class="opt">选填，方便以后查账</span></label>
    <input id="note" maxlength="80" placeholder="客户昵称 / 订单号 / 渠道">
    <button class="gen" id="genBtn">生 成 授 权 码</button>
    <div class="res" id="hint"></div>
    <div class="codebox" id="box">
      <div class="code" id="out"></div>
      <div class="meta" id="meta"></div>
      <button class="copy" id="copyBtn">复制授权码</button>
    </div>
    <div class="tip">授权码直接写入当前授权服务数据库，与在线订单、续费、设备绑定共用同一套授权体系。</div>
  </card>

<script>
  const $ = id => document.getElementById(id);
  let edition = "pro", plan = "1y";
  document.querySelectorAll(".tier button").forEach(btn => {
    btn.onclick = () => {
      const grp = btn.parentElement;
      const ed = grp.dataset.edition;
      document.querySelectorAll(".tier button").forEach(x => x.classList.remove("on"));
      btn.classList.add("on");
      edition = ed; plan = btn.dataset.plan;
    };
  });
  $("mid").addEventListener("input", () => { $("mid").value = $("mid").value.trim().toUpperCase(); });
  $("genBtn").onclick = async () => {
    const server = ($("server").value || "").trim().replace(/\\/+$/, "");
    const token = ($("token").value || "").trim();
    const mid = ($("mid").value || "").trim().toUpperCase();
    const note = ($("note").value || "").trim();
    if (!server) { $("hint").className = "res bad"; $("hint").textContent = "请填写授权服务地址"; return; }
    if (!token) { $("hint").className = "res bad"; $("hint").textContent = "请填写管理员令牌"; return; }
    $("genBtn").disabled = true; $("genBtn").textContent = "生成中…";
    $("hint").className = "res"; $("hint").textContent = "正在调用授权服务…";
    try {
      const r = await pywebview.api.gen({server, token, edition, plan, mid, note});
      if (r.ok) {
        $("out").textContent = r.key;
        $("meta").innerHTML = `${r.edition_name} · ${r.plan_name} · ${r.expire_text} · ${r.seats} 台设备<br>${r.bind_text}`;
        $("box").style.display = "block";
        $("hint").className = "res ok"; $("hint").textContent = "已签发，可直接复制发给客户。";
      } else {
        $("box").style.display = "none";
        $("hint").className = "res bad"; $("hint").textContent = r.error || "生成失败";
      }
    } catch (e) {
      $("box").style.display = "none";
      $("hint").className = "res bad"; $("hint").textContent = String(e).slice(0, 120);
    } finally {
      $("genBtn").disabled = false; $("genBtn").textContent = "生 成 授 权 码";
    }
  };
  $("copyBtn").onclick = async () => {
    try { await navigator.clipboard.writeText($("out").textContent); }
    catch (e) { const ta = document.createElement("textarea"); ta.value = $("out").textContent; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
    $("copyBtn").textContent = "已复制 ✓"; setTimeout(() => $("copyBtn").textContent = "复制授权码", 1500);
  };
</script>
</body>
</html>"""


class Api:
    def gen(self, data):
        server = (data.get("server") or "").strip().rstrip("/")
        token = (data.get("token") or "").strip()
        edition = data.get("edition") or "pro"
        plan = data.get("plan") or "1y"
        mid = (data.get("mid") or "").strip().upper()
        note = (data.get("note") or "").strip()
        try:
            r = requests.post(
                server + "/api/admin/licenses/issue",
                json={"edition": edition, "plan": plan, "machine_id": mid, "note": note},
                headers={"X-Admin-Token": token, "Content-Type": "application/json"},
                timeout=12)
            body = r.json() if r.content else {}
            if r.status_code >= 400 or not body.get("ok"):
                return {"ok": False, "error": body.get("error") or body.get("message") or ("授权服务返回 %s" % r.status_code)}
            lic = body.get("license") or {}
            return {
                "ok": True, "key": lic.get("license_key", ""),
                "edition_name": lic.get("edition_name", ""), "plan_name": lic.get("plan_name", ""),
                "expire_text": ("到期 " + lic["expire_at"]) if lic.get("expire_at") else "永久有效",
                "seats": lic.get("max_machines", 0),
                "bind_text": ("已绑定 " + lic["machine_id"]) if lic.get("machine_id") else "未绑定设备，首台激活自动绑定",
            }
        except requests.exceptions.ConnectionError:
            return {"ok": False, "error": "连不上授权服务（%s）。请先启动授权服务，或检查地址和端口是否正确。" % server}
        except requests.exceptions.Timeout:
            return {"ok": False, "error": "授权服务响应超时，请检查网络或服务状态。"}
        except requests.RequestException as e:
            return {"ok": False, "error": "请求授权服务失败：%s" % e}
        except Exception as e:
            return {"ok": False, "error": str(e)}


def main():
    api = Api()
    html = HTML.replace("__SERVER__", DEFAULT_SERVER.replace('"', "&quot;")).replace("__TOKEN__", DEFAULT_TOKEN.replace('"', "&quot;"))
    win = webview.create_window("授权码生成器", html=html, js_api=api,
                                width=620, height=830, resizable=False)
    webview.start(debug=False)


if __name__ == "__main__":
    main()

