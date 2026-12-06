/* ============ 奇异点AI多维剪辑工具 · 前端逻辑 ============ */
"use strict";

// 数字人相关功能临时隐藏开关：true = 隐藏，false = 恢复显示（不改后端能力）
const HIDE_DIGITAL_HUMAN = true;

// 订阅提示临时隐藏开关：true = 隐藏左侧首发活动卡，并放行文案合成语音 / 音色库；
// false = 恢复原来的订阅提示与门禁。改这一处即可，别改下面的业务逻辑。
const TEMP_HIDE_SUB_PROMPTS = true;
if (!TEMP_HIDE_SUB_PROMPTS) document.body.classList.remove("temp-sub-hide");

const S = {
  cfg: null,          // /api/state -> config
  license: null,
  avatars: [],
  videos: [],
  customVoices: [],
  voiceLimit: 0,
  tab: "mix",
  selectedId: null,   // 生成页选中的形象
  editId: null,
  regenId: null,
  confirmCb: null,
  libSel: new Set(),   // 视频库多选（删除/发布用，存库内相对路径）
  libRoot: "",
  libRel: "",
  libFolders: [],
  libVideos: [],
  jobTimers: {},
  videoTimers: {},
  voiceOptions: [],
  durationOptions: [5, 10],
  voiceListUrl: "",
  audioMode: "audio",   // audio = 上传音频驱动（默认）；tts = 文案合成语音（单独订阅）
  audioRel: "",       // 已上传音频的相对路径
  audioName: "",
  editVoiceId: null,
  voiceFilesArr: [],
  licensePrompted: false,
  subPlans: [],
  subQuote: null,
  subEdition: "personal",
  subSelected: null,
  subOrder: null,
  subPollTimer: null,
  ordersPage: 1,
  ordersPageSize: 20,
  ordersTotalPages: 1,
};

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ---------------- API ---------------- */
async function api(url, opts = {}) {
  try {
    const r = await fetch(url, opts);
    const data = await r.json().catch(() => ({}));
    if (!data.ok) {
      if (data.code === "FeatureLocked" || data.code === "TrialExpired" || data.code === "LicenseExpired") {
        if (typeof showRenewPrompt === "function") showRenewPrompt();
      }
      throw new Error(data.error || data.message || "请求失败");
    }
    return data;
  } catch (e) {
    toast(e.message || "网络错误", true);
    throw e;
  }
}

/* ---------------- Toast ---------------- */
let toastTimer = null;
function toast(msg, isErr = false) {
  const t = $("toast");
  t.textContent = msg;
  t.className = "toast " + (isErr ? "err" : "ok");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 3800);
}

/* 用户端：订阅功能（形象管理 / 生成视频）的预告提示 */
function showComingSoon(tab) {
  const m = $("modalComingSoon");
  if (!m) return;
  if ($("comingTitle")) $("comingTitle").textContent = (tab === "create" ? "数字人生成视频" : "数字人形象管理") + " · 即将上架";
  if ($("comingMsg")) $("comingMsg").textContent = "该功能预计 12 月 15 日上架，可联系客服单独订阅。";
  m.classList.remove("hidden");
}

function showNotice(title, msg) {
  const m = $("modalComingSoon");
  if (!m) { toast(title, false); return; }
  if ($("comingTitle")) $("comingTitle").textContent = title;
  if ($("comingMsg")) $("comingMsg").textContent = msg;
  m.classList.remove("hidden");
}

/* ---------------- 初始化 ---------------- */
async function init() {
  bindStatic();
  bindLicense();
  bindExpireGuards();
  try {
    const st = await api("/api/state");
    S.cfg = st.config;
    S.voiceOptions = st.voices || [];
    S.customVoices = st.custom_voices || [];
    S.voiceLimit = Number.isFinite(Number(st.voice_limit)) ? Number(st.voice_limit) : 0;
    S.voiceListUrl = st.voice_list_url || "";
    S.durationOptions = st.duration_options || [5, 10];
    S.license = st.license || null;
    document.getElementById("pillLimit").textContent = st.avatar_limit;
    document.getElementById("voiceLimit").textContent = S.voiceLimit > 0 ? S.voiceLimit : "不限";
    fillSettings();
    applyResByModel();
    fillVoiceSelects();
    fillDurationSelect();
    applyStatePills();
    renderLicense(S.license);
    syncLicenseGate(S.license);
    bindSubscription();
    bindOrders();
    mixInit();
    bindAdminUI();
    bindDashboard();
    refreshAdminUI();
    applyFeatureVisibility();
    if (S.cfg && S.cfg.admin_mode) switchTab("dashboard");  // 管理员设备默认直达管理后台
    else switchTab("mix");  // 用户端默认进视频混剪
  } catch (e) { /* toast already shown */ }
  await Promise.all([loadAvatars(), loadVideos(), loadVoices()]);
  syncMixSaveDefault();
  // 前台活跃心跳：页面可见时每 30 秒一次，作为“真实使用时长”的判定依据
  const telePing = () => {
    if (document.visibilityState === "visible") fetch("/api/telemetry/ping").catch(() => {});
  };
  telePing();
  setInterval(telePing, 30000);
  // 每分钟刷新一次授权状态，试用期在运行中到期时立即上锁
  setInterval(() => { if (S.license) refreshLicense(); }, 60000);
}

/* ---------------- 授权 ---------------- */
const SUPPORT_WECHAT = "dajing182";   // 授权客服微信

// 三档基准价（单位：分）。实际售价由授权服务端 plans.json 下发，前端只负责展示。
const SUB_LOOP_FEAT = {
  main: "含视频循环发布功能，完全解放双手",
  sub: "对生成的海量视频自动分类，每天自动发布不同分类的内容；所有分类都发布过一遍后，自动回到第一个分类继续循环。极大降低账号话题重复度，让每天发布的内容看起来都不一样。",
};
const SUB_FALLBACK_PLANS = [
  {
    edition: "free", edition_name: "免费版", plan: "free", plan_name: "免费", amount_fen: 0, max_machines: 1,
    desc: "先把工具用起来，核心生成不设期限",
    features: ["一台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
               "不含声音克隆", "不含自定义音色", "不含视频循环发布"],
  },
  {
    edition: "pro", edition_name: "进阶版", plan: "1y", plan_name: "1 年", amount_fen: 39900, max_machines: 1,
    desc: "完整自动化：克隆自己的声音，批量出片后自动分类循环发布",
    features: ["一台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
               "含声音克隆", "含自定义音色，不限数量", SUB_LOOP_FEAT],
  },
  {
    edition: "ent", edition_name: "企业版", plan: "1y", plan_name: "1 年", amount_fen: 129900, max_machines: 6,
    desc: "多机位协作，6 台电脑共用一套授权",
    features: ["6 台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
               "含声音克隆", "含自定义音色，不限数量", SUB_LOOP_FEAT],
  },
];
const SUB_CAMPAIGN_LINES = [
  "免费版先把工具用起来；进阶版 399 元/年，解锁声音克隆与视频循环发布。",
  "进阶版 399 元/年：克隆自己的声音，批量出片后自动分类、循环发布。",
  "企业版 1299 元/年，6 台电脑共用一套授权，多机位同时出片。",
  "一年 399，先把声音克隆和循环发布拿到手；要上多台电脑再升企业版。",
];
function priceText(fen) {
  return (Number(fen || 0) / 100).toFixed(2).replace(/\.00$/, "").replace(/(\.\d)0$/, "$1");
}
function startSubCampaignRotate() {
  const line = $("subCampaignLine");
  if (!line || line.dataset.fixed) return;
  line.dataset.fixed = "1";
  line.textContent = "同样批量出片，大模型每年消耗在上千元；本软件进阶版一年 399 元，功能还会持续更新优化。";
}

function showTtsPaidNotice() {
  return;
}

function fallbackCopy(v, done) {
  const ta = document.createElement("textarea");
  ta.value = v; document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); done(); } catch (e) { toast("复制失败，请手动复制", true); }
  document.body.removeChild(ta);
}
function copyText(v, okMsg) {
  if (!v) return;
  const done = () => toast(okMsg || "已复制");
  if (navigator.clipboard && window.isSecureContext !== false) {
    navigator.clipboard.writeText(v).then(done).catch(() => fallbackCopy(v, done));
    return;
  }
  fallbackCopy(v, done);
}

/* 是否处于到期状态（软锁：只冻结生成/发布/新建等写操作） */
function licLocked(st) {
  return !!st && (st.status === "expired" || st.status === "license_expired");
}

/* 声音克隆是否可用：免费版不支持，进阶版 / 企业版支持 */
function voiceCloneAllowed(st) {
  st = st || S.license || {};
  if (st.can_voice_clone === false) return false;
  if (st.can_voice_clone === true) return true;
  return st.status === "licensed" && String(st.edition || "") !== "free";
}
/* 音色库免费版提示与入口状态 */
function syncVoiceGate(st) {
  const tip = $("voicePaidTip"), btn = $("btnNewVoice"), note = $("voiceHeadNote");
  const ok = voiceCloneAllowed(st);
  if (tip) tip.classList.toggle("hidden", ok);
  if (btn) {
    btn.disabled = !ok;
    btn.title = ok ? "" : "声音克隆属于进阶版 / 企业版功能";
    btn.style.opacity = ok ? "" : ".55";
    btn.style.cursor = ok ? "" : "not-allowed";
  }
  if (note) {
    note.textContent = ok
      ? "系统音色与专属音色都可直接使用，音色数量不限，不额外收费。"
      : "免费版可使用全部系统音色；克隆自己的音色属于进阶版功能。";
  }
}

/* 到期提示弹窗；默认每次启动只自动弹一次，用户点“仅查看”后不再打扰 */
function syncLicenseGate(st, force) {
  st = st || S.license;
  syncVoiceGate(st);
  const mask = $("modalLicenseLock");
  if (!mask) return;
  if (!licLocked(st)) {
    mask.classList.add("hidden");
    document.body.classList.remove("lic-locked");
    S.licensePrompted = false;
    return;
  }
  if ($("lockTitle")) $("lockTitle").textContent = "授权已到期";
  if ($("lockMsg")) $("lockMsg").textContent =
    `授权有效期至 ${st.expire_at || ""}，已结束。视频库仍可查看，续费后恢复发布、混剪与生成。`;
  if ($("lockWechat")) $("lockWechat").textContent = SUPPORT_WECHAT;
  if (!S.licensePrompted || force) {
    mask.classList.remove("hidden");
    S.licensePrompted = true;
  }
}
function showRenewPrompt() {
  syncLicenseGate(S.license, true);
}

async function activateLicense(key, btn, warnId, warnTextId) {
  key = (key || "").trim().toUpperCase();
  if (!key) { toast("请输入授权码", true); return false; }
  if (btn) btn.disabled = true;
  try {
    const r = await fetch("/api/license/activate", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ license_key: key }),
    });
    const d = await r.json().catch(() => ({}));
    if (d.ok) {
      S.license = d.license;
      renderLicense(S.license);
      syncLicenseGate(S.license, false);
      const w = $(warnId); if (w) w.hidden = true;
      toast(d.message || "激活成功");
      if (btn) btn.disabled = false;
      return true;
    }
    const w = $(warnId);
    if (w) { w.hidden = false; const wt = $(warnTextId); if (wt) wt.textContent = d.message || "激活失败，请检查授权码"; }
    toast(d.message || "激活失败", true);
  } catch (e) { toast("网络错误", true); }
  if (btn) btn.disabled = false;
  return false;
}

function bindLicense() {
  const copies = [
    ["btnCopyMachine", "licMachine", "设备码已复制，可发给客服核对授权"],
  ];
  copies.forEach(([btnId, inputId, msg]) => {
    const b = $(btnId);
    if (b) b.addEventListener("click", () => copyText(($(inputId) || {}).value, msg));
  });
  ["btnCopyServiceWx", "btnCopyLockWx"].forEach((id) => {
    const b = $(id);
    if (b) b.addEventListener("click", () => copyText(SUPPORT_WECHAT, "客服微信已复制：" + SUPPORT_WECHAT));
  });
  const a1 = $("btnActivateKey");
  if (a1) a1.addEventListener("click", async () => {
    await activateLicense(($("licKey") || {}).value, a1, "licWarn", "licWarnText");
  });
  const a2 = $("btnLockActivate");
  if (a2) a2.addEventListener("click", async () => {
    const ok = await activateLicense(($("lockKey") || {}).value, a2, "lockWarn", "lockWarnText");
    if (ok && $("lockKey")) $("lockKey").value = "";
  });
  const go = $("btnGoSubscribe");
  if (go) go.addEventListener("click", () => switchTab("subscribe"));
  const goLock = $("btnLockSubscribe");
  if (goLock) goLock.addEventListener("click", () => { closeModal("modalLicenseLock"); switchTab("subscribe"); });
  const browse = $("btnLockBrowse");
  if (browse) browse.addEventListener("click", () => closeModal("modalLicenseLock"));
  const side = $("sideLicenseCard");
  if (side) side.addEventListener("click", () => switchTab("subscribe"));
  const sideBtn = $("sideLicBtn");
  if (sideBtn) sideBtn.addEventListener("click", (e) => { e.stopPropagation(); switchTab("subscribe"); });
  const voiceUp = $("btnVoiceUpgrade");
  if (voiceUp) voiceUp.addEventListener("click", () => switchTab("subscribe"));
  const sync = $("btnSyncLicense");
  if (sync) sync.addEventListener("click", refreshLicense);
  const svc = $("licServiceWx");
  if (svc) svc.value = SUPPORT_WECHAT;
}

/* 到期后前端先拦一层，避免打开创建弹窗；后端仍有最终闸门 */
function bindExpireGuards() {
  const blocked = new Set([
    "btnNewAvatar", "btnUploadAvatar", "btnAiAvatar", "btnRegenGo",
    "btnGenerate",
    "btnMixGenerate", "pubStartBtn", "pubScheduleBtn", "libPublishSel",
  ]);
  document.addEventListener("click", (e) => {
    if (!licLocked(S.license)) return;
    const btn = e.target && e.target.closest ? e.target.closest("button") : null;
    if (!btn || !blocked.has(btn.id)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    showRenewPrompt();
  }, true);
}

function showSysError(msg) {
  const box = $("sysErrHint");
  if (!box) { toast(msg || "操作失败", true); return; }
  box.hidden = false;
  const t = $("sysErrHintTitle"), tx = $("sysErrHintText");
  if (t) t.textContent = "生成失败";
  if (tx) tx.textContent = msg || "操作失败，请重试。";
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}
function licBadgeClass(st) {
  if (st.status === "licensed") return "licensed";
  if (st.status === "license_expired" || st.status === "expired") return "expired";
  return "trial";
}
const EDITION_LABEL = { free: "免费版", pro: "进阶版", ent: "企业版", personal: "进阶版", team: "企业版" };
function isFreeEdition(st) {
  return !st || st.status !== "licensed" || String(st.edition || "free") === "free";
}
function editionLabel(st) {
  if (!st) return "免费版";
  if (st.status === "licensed") return EDITION_LABEL[st.edition] || st.tier_name || "已授权";
  return "免费版";
}
function _daysText(st) {
  const days = Math.max(0, Math.ceil(Number(st.remaining_days || 0)));
  return days <= 0 ? "0 天" : days + " 天";
}
function sideTierLabel(st) {
  let t = String((st && st.tier_name) || "").replace(/\s*·\s*/g, " ").trim();
  t = t.replace(/年版/g, "年").replace(/永久版/g, "永久");
  return t || "免费版";
}
function sideExpireLabel(st) {
  const d = String((st && st.expire_at) || "").trim();
  if (!d) return "永久有效";
  const m = d.match(/(\d{4})-(\d{2})-(\d{2})/);
  return m ? ("到期 " + m[1] + "." + m[2] + "." + m[3]) : ("到期 " + d);
}
function renderSideLicense(st) {
  const card = $("sideLicenseCard");
  if (!card || !st) return;
  card.classList.remove("trial", "warn", "expired", "licensed");
  const badge = $("sideLicBadge"), plan = $("sideLicPlan"), days = $("sideLicDays"), text = $("sideLicText"), btn = $("sideLicBtn");
  if (st.status === "licensed") {
    card.classList.add("licensed");
    if (badge) badge.textContent = "已授权";
    if (plan) plan.textContent = sideTierLabel(st);
    if (days) days.textContent = sideExpireLabel(st);
    if (text) text.textContent = "";
    if (btn) btn.textContent = "续费 / 管理";
  } else if (st.status === "expired" || st.status === "license_expired") {
    card.classList.add("expired");
    if (badge) badge.textContent = "已到期";
    if (plan) plan.textContent = "";
    if (days) days.textContent = "暂停";
    if (text) text.textContent = `授权已到期（${st.expire_at || ""}）`;
    if (btn) btn.textContent = "立即续费";
  } else {
    card.classList.add("trial");
    if (badge) badge.textContent = "免费版";
    if (plan) plan.textContent = "";
    if (days) days.textContent = "长期可用";
    if (text) text.textContent = "1 台电脑 · 不含声音克隆、自定义音色";
    if (btn) btn.textContent = "升级进阶版";
  }
}
function renderLicense(st) {
  if (!st) return;
  const badge = $("licBadge"), info = $("licInfo"), mach = $("licMachine"), warn = $("licWarn");
  if (badge) {
    badge.className = "badge " + licBadgeClass(st);
    if (st.status === "licensed") badge.textContent = (st.tier_name || "授权版") + " · 已授权";
    else if (st.status === "license_expired") badge.textContent = "授权已到期";
    else badge.textContent = "免费版";
  }
  if (mach) mach.value = st.machine_id || "";
  if (info) {
    if (st.status === "licensed") {
      const dur = st.expire_at ? `有效期至 <b>${esc(st.expire_at)}</b>` : "永久有效";
      info.innerHTML = `<span>已激活 <b>${esc(st.tier_name || "授权版")}</b>（${dur}）· 设备额度 <b>${esc(st.seats || "")}</b> 台 · 设备码 ${esc(st.machine_id || "")}</span>`;
      if (warn) warn.hidden = true;
    } else if (st.status === "license_expired") {
      info.innerHTML = `<span>授权已到期（${esc(st.expire_at || "")}），续费后从原到期日顺延。</span>`;
    } else {
      info.innerHTML = `<span>免费版：1 台电脑 · 核心生成不限期限 · 不含声音克隆、自定义音色与视频循环发布 · 设备码 ${esc(st.machine_id || "")}</span>`;
    }
  }
  const lh = $("licenseHint");
  if (lh) {
    const lhTitle = $("licenseHintTitle"), lhText = $("licenseHintText");
    if (st.status === "license_expired") {
      lh.hidden = false;
      if (lhTitle) lhTitle.textContent = "授权已到期";
      if (lhText) lhText.textContent = `授权有效期至 ${esc(st.expire_at || "")}，已结束。续费后自动恢复，续费时间按原到期日顺延。`;
    } else lh.hidden = true;
  }
  renderSideLicense(st);
  if (typeof subRenderCurrent === "function") subRenderCurrent(st);
}
async function refreshLicense() {
  try {
    const st = await api("/api/state");
    S.license = st.license; renderLicense(S.license); syncLicenseGate(S.license);
    return S.license;
  } catch (e) {}
}

/* ---------------- 软件订购 ---------------- */
function money(fen) {
  return "¥" + (Number(fen || 0) / 100).toFixed(2);
}
function subOnEnter() {
  subRenderCurrent(S.license);
  subLoadPlans();
}
function subRenderCurrent(st) {
  if (!st) return;
  const badge = $("subLicBadge"), info = $("subLicInfo"), hero = $("subHeroStatus"), tip = $("subServerTip");
  if (badge) {
    badge.className = "badge " + licBadgeClass(st);
    badge.textContent = st.status === "licensed" ? (st.tier_name || "已授权") : (st.status === "license_expired" ? "已到期" : "免费版");
  }
  if (info) {
    if (st.status === "licensed") {
      info.innerHTML = `<span>已激活 <b>${esc(st.tier_name || "")}</b> · ${st.expire_at ? "有效期至 <b>" + esc(st.expire_at) + "</b>" : "永久有效"} · 设备额度 <b>${esc(st.seats || "")}</b> 台 · 授权码 ${esc(st.license_key || "—")}</span>`;
    } else if (st.status === "license_expired") {
      info.innerHTML = `<span>授权已到期。视频库仍可查看，续费后恢复发布、混剪与生成。</span>`;
    } else {
      info.innerHTML = `<span>免费版：<b>1 台电脑</b> · 核心生成不限期限 · 不含声音克隆、自定义音色与视频循环发布 · 本机设备码 ${esc(st.machine_id || "")}</span>`;
    }
  }
  if (hero) hero.textContent = st.status === "licensed" ? (st.tier_name || "已授权") : (st.status === "license_expired" ? "已到期" : "免费版");
  if (tip) {
    const configured = !!(S.cfg && S.cfg.license_server_configured);
    tip.textContent = configured
      ? "下单后联系客服 dajing182 付款，客服核对后为你开通授权。"
      : "暂未开通在线支付，直接联系客服 dajing182 获取授权码。";
    tip.classList.toggle("bad", false);
  }
  const curEd = st.status === "licensed" ? (EDITION_KEY_OF[st.edition] || "pro") : "free";
  S.subEdition = curEd;
  S.subEditionLocked = st.status === "licensed";
  document.querySelectorAll(".sub-edition-btn").forEach((b) => b.classList.toggle("active", b.dataset.edition === curEd));
  S.subPermanent = !!(st.status === "licensed" && st.permanent);
}
const EDITION_KEY_OF = { free: "free", pro: "pro", ent: "ent", personal: "pro", team: "ent" };
async function subLoadPlans() {
  const grid = $("subPlanGrid");
  if (!grid) return;
  grid.innerHTML = `<div class="sub-loading">正在读取套餐…</div>`;
  let d = {};
  try {
    const r = await fetch("/api/subscription/plans");
    d = await r.json().catch(() => ({}));
  } catch (e) { d = {}; }
  const remotePlans = (d && d.ok && Array.isArray(d.plans)) ? d.plans : [];
  S.subPlans = remotePlans.length ? remotePlans : SUB_FALLBACK_PLANS;
  if (d.license) S.license = d.license;
  await subLoadQuotes();
  if (!S.subSelected || !S.subPlans.some((p) => p.edition === S.subSelected)) {
    const lic = S.license || {};
    const cur = lic.status === "licensed" ? (EDITION_KEY_OF[lic.edition] || "pro") : "free";
    S.subSelected = (cur === "free" && S.subPlans.some((p) => p.edition === "pro")) ? "pro" : cur;
  }
  subRenderPlans();
  subRenderSummary();
}

// 升级报价：由云端按「真实实付金额 ÷ 已购天数 × 剩余天数」折算抵扣
async function subLoadQuotes() {
  const key = ((S.license || {}).license_key || "").trim();
  S.subQuote = null;
  if (!key) return;
  try {
    const r = await fetch("/api/subscription/upgrade-options?license_key=" + encodeURIComponent(key));
    const d = await r.json().catch(() => ({}));
    if (d && d.ok && Array.isArray(d.options)) S.subQuote = d;
  } catch (e) { /* 云端不可用时按续费兜底 */ }
}

function subQuoteFor(item) {
  const q = S.subQuote;
  if (q && Array.isArray(q.options)) {
    const o = q.options.find((x) => x.plan === item.plan && x.edition === item.edition);
    if (o) return o;
  }
  return { kind: "renew", allowed: true, credit_fen: 0,
           pay_fen: Number(item.amount_fen || 0), amount_fen: Number(item.amount_fen || 0) };
}
const EDITION_RANK = { free: 0, pro: 1, ent: 2 };
const DEFAULT_FEATS = {
  free: ["一台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
         "不含声音克隆", "不含自定义音色", "不含视频循环发布"],
  pro: ["一台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
        "含声音克隆", "含自定义音色，不限数量", SUB_LOOP_FEAT],
  ent: ["6 台电脑视频多维混剪，数字人、音乐、字幕、封面全部可用", "批量发布，支持 15 个主流平台",
        "含声音克隆", "含自定义音色，不限数量", SUB_LOOP_FEAT],
};
const DEFAULT_DESC = {
  free: "先把工具用起来，核心生成不设期限",
  pro: "完整自动化：克隆自己的声音，批量出片后自动分类循环发布",
  ent: "多机位协作，6 台电脑共用一套授权",
};
function subRenderPlans() {
  const grid = $("subPlanGrid");
  if (!grid) return;
  const items = (S.subPlans || []).slice()
    .sort((a, b) => (EDITION_RANK[a.edition] ?? 9) - (EDITION_RANK[b.edition] ?? 9));
  if (!items.length) { grid.innerHTML = `<div class="sub-loading">套餐读取失败，请稍后重试</div>`; return; }
  const lic = S.license || {};
  const curEd = lic.status === "licensed" ? (EDITION_KEY_OF[lic.edition] || "pro") : "free";
  const curExpired = lic.status === "license_expired";
  grid.innerHTML = items.map((p) => {
    const key = p.edition;
    const sel = key === S.subSelected;
    const q = subQuoteFor(p);
    const free = key === "free" || !Number(p.amount_fen || 0);
    const upgrade = q.kind === "upgrade";
    const blocked = !free && (q.kind === "downgrade" || q.allowed === false);
    const priceMain = upgrade && q.credit_fen > 0
      ? `<small>补差 ¥</small>${priceText(q.pay_fen)}<span class="sub-plan-cur">元</span>`
      : (free ? `<small>¥</small>0<span class="sub-plan-cur">元</span>`
              : `<small>¥</small>${priceText(p.amount_fen)}<span class="sub-plan-cur">元/年</span>`);
    const priceOld = upgrade && q.credit_fen > 0
      ? `<div class="sub-plan-oldprice">原价 ¥${priceText(p.amount_fen)} · 已购抵扣 ¥${priceText(q.credit_fen)}</div>` : "";
    const desc = p.desc || DEFAULT_DESC[key] || "";
    const feats = Array.isArray(p.features) && p.features.length ? p.features : (DEFAULT_FEATS[key] || []);
    const featsHtml = feats.map((f) => {
      const obj = (f && typeof f === "object") ? f : { main: String(f) };
      const main = obj.main || "";
      const sub = obj.sub || "";
      const no = /^不含/.test(main);
      return `<span class="${no ? "off" : ""}"><i>${no ? "✕" : "✓"}</i><div class="feat-txt">${esc(main)}${sub ? `<div class="feat-sub">${esc(sub)}</div>` : ""}</div></span>`;
    }).join("");
    let btnText, btnDisabled = false;
    if (free) {
      const onFree = curEd === "free" && !curExpired;
      btnText = onFree ? "当前使用中" : "已在使用付费版";
      btnDisabled = true;
    } else if (curEd === key && !curExpired && !upgrade) {
      btnText = "续费 1 年";
    } else if (blocked) {
      btnText = "不可选"; btnDisabled = true;
    } else if (upgrade) {
      if (q.pay_fen <= 0) btnText = "免费升级";
      else btnText = (q.credit_fen > 0) ? `升级 · 补差 ¥${priceText(q.pay_fen)}` : `升级到${EDITION_LABEL[key] || p.edition_name || ""} ¥${priceText(q.pay_fen)}`;
    } else {
      btnText = sel ? "已选择" : "选择此套餐";
    }
    return `<div class="sub-plan ${sel ? "selected" : ""} ${key === "pro" ? "hot" : ""} ${blocked ? "disabled" : ""}" data-edition="${esc(key)}" data-plan="${esc(p.plan)}">
      <div class="sub-plan-head">
        <div class="sub-plan-name">${esc(p.edition_name || EDITION_LABEL[key] || "")}</div>
        ${free ? `<span class="sub-plan-tag ghost">长期可用</span>` : `<span class="sub-plan-tag">现活动价</span>`}
      </div>
      <div class="sub-plan-desc">${esc(desc)}</div>
      <div class="sub-plan-price">${priceMain}</div>
      ${priceOld}
      <div class="sub-plan-feats">${featsHtml}</div>
      <button class="sub-plan-select" type="button" ${btnDisabled ? "disabled" : ""}>${btnText}</button>
    </div>`;
  }).join("");
  grid.querySelectorAll(".sub-plan:not(.disabled)").forEach((el) => {
    el.addEventListener("click", () => {
      const ed = el.dataset.edition;
      if (ed === "free") return;
      S.subSelected = ed;
      subRenderPlans();
      subRenderSummary();
    });
  });
}

function subRenderSummary() {
  const box = $("subOrderSummary"), btn = $("subPayBtn");
  if (!box) return;
  const item = (S.subPlans || []).find((p) => p.edition === S.subSelected);
  const st = S.license || {};
  const q = item ? subQuoteFor(item) : null;
  const upgrade = !!(q && q.kind === "upgrade");
  if (S.subPermanent && !upgrade) {
    box.innerHTML = `<div class="sub-summary-empty">当前已是<b>永久授权</b>，无需续费。</div>`;
    if (btn) btn.disabled = true;
    return;
  }
  if (!item) {
    box.innerHTML = `<div class="sub-summary-empty">请选择左侧套餐</div>`;
    if (btn) btn.disabled = true;
    return;
  }
  if (q && (q.kind === "downgrade" || q.allowed === false)) {
    box.innerHTML = `<div class="sub-summary-empty">${esc(q.reason || "该档位不可选")}。当前为 <b>${esc(st.edition_name || "")} ${esc(st.plan_name || "")}</b>。</div>`;
    if (btn) btn.disabled = true;
    return;
  }
  const renew = st.status === "licensed" && st.license_key && !upgrade;
  const due = upgrade ? q.pay_fen : Number(item.amount_fen || 0);
  const cur = (S.subQuote || {}).current || {};
  const creditLine = upgrade && q.credit_fen > 0
    ? `<div class="sub-summary-line"><span>已购抵扣${cur.remain_days != null && !cur.permanent ? `（剩余 ${cur.remain_days} 天）` : "（永久版全额）"}</span><b class="sub-credit">-${money(q.credit_fen)}</b></div>`
    : "";
  const oldLine = upgrade && q.credit_fen > 0
    ? `<div class="sub-summary-line"><span>目标套餐原价</span><b>${money(q.amount_fen)}</b></div>` : "";
  box.innerHTML = `
    <div class="sub-summary-line"><span>版本</span><b>${esc(item.edition_name)}${upgrade && st.edition !== item.edition ? "（由" + esc(st.edition_name || "现版本") + "升级）" : ""}</b></div>
    <div class="sub-summary-line"><span>年限</span><b>${esc(item.plan_name)}</b></div>
    <div class="sub-summary-line"><span>设备额度</span><b>${item.max_machines} 台</b></div>
    ${oldLine}
    ${creditLine}
    <div class="sub-summary-line"><span>授权方式</span><b>${upgrade ? "升级原授权" : (renew ? "续费原授权" : "新购授权")}</b></div>
    ${renew ? `<div class="sub-summary-line"><span>授权码</span><b>${esc(st.license_key)}</b></div>` : ""}
    <div class="sub-summary-line sub-summary-total"><span>应付</span><b>${money(due)}</b></div>`;
  if (btn) {
    btn.disabled = false;
    btn.textContent = upgrade ? (due > 0 ? "生成升级订单" : "确认免费升级") : "生成订单";
    btn.classList.remove("contact-mode");
  }
  const note = $("subPayNote");
  if (note) {
    note.textContent = upgrade
      ? "升级即时生效，新周期从开通日重新计算；抵扣按你购买时的实付金额与实际剩余天数折算，不是按当前挂牌价。"
      : "下单后联系客服 dajing182 获取授权码";
  }
}
async function subCreateOrder() {
  const item = (S.subPlans || []).find((p) => p.edition === S.subSelected);
  if (!item) { toast("请先选择套餐", true); return; }
  const st = S.license || {};
  const q = subQuoteFor(item);
  const upgrade = q.kind === "upgrade";
  if (S.subPermanent && !upgrade) { toast("当前已是永久授权，无需续费"); return; }
  if (!upgrade && !item.amount_fen) { toast("该套餐价格尚未设置", true); return; }
  if (!(S.cfg && S.cfg.license_server_configured)) {
    toast("暂未开通在线支付，请联系客服 dajing182 获取授权码");
    return;
  }
  const btn = $("subPayBtn");
  if (btn) btn.disabled = true;
  try {
    const d = await api("/api/subscription/order", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        plan: item.plan, edition: item.edition,
        license_key: (S.license || {}).license_key || "",
        upgrade: upgrade,
        buyer_note: upgrade ? ("升级至 %s %s" % [item.edition_name, item.plan_name]) : "",
      }),
    });
    S.subOrder = d.order || {};
    if (upgrade && q.pay_fen <= 0) {
      toast("升级已生效");
      await refreshLicense();
      syncLicenseGate(S.license, false);
      subLoadPlans();
      return;
    }
    subShowPay(S.subOrder, d.payment_message || "");
  } catch (e) { /* toast */ }
  if (btn) btn.disabled = false;
}
function subShowPay(order, paymentMessage) {
  if (!order || !order.order_no) return;
  const modal = $("subPayModal");
  if (modal) modal.classList.remove("hidden");
  if ($("subOrderNo")) $("subOrderNo").textContent = order.order_no;
  if ($("subAmount")) $("subAmount").textContent = order.amount_text || money(order.amount_fen);
  if ($("subPayStatus")) $("subPayStatus").textContent = "待联系客服";
  if ($("subPayStatus")) $("subPayStatus").className = "badge trial";
  if ($("subPayHelp")) {
    $("subPayHelp").textContent = "付款后由客服为你开通授权，点「我已完成支付」可查状态";
  }
  subStartPoll(order.order_no);
}
function subStartPoll(orderNo) {
  if (S.subPollTimer) clearInterval(S.subPollTimer);
  let count = 0;
  S.subPollTimer = setInterval(async () => {
    count += 1;
    if (count > 100) { clearInterval(S.subPollTimer); S.subPollTimer = null; return; }
    try {
      const d = await api("/api/subscription/order/" + encodeURIComponent(orderNo));
      const order = d.order || {};
      if (d.license) { S.license = d.license; renderLicense(S.license); }
      if (order.status === "paid") {
        clearInterval(S.subPollTimer); S.subPollTimer = null;
        if ($("subPayStatus")) { $("subPayStatus").textContent = "已开通"; $("subPayStatus").className = "badge licensed"; }
        if ($("subPayHelp")) $("subPayHelp").textContent = "授权已生效，正在刷新软件状态…";
        if ($("subQrMask")) $("subQrMask").classList.add("hidden");
        toast("授权已开通");
        await refreshLicense();
        syncLicenseGate(S.license, false);
        setTimeout(() => { if ($("subPayModal")) $("subPayModal").classList.add("hidden"); }, 1800);
      } else if (order.status === "closed") {
        clearInterval(S.subPollTimer); S.subPollTimer = null;
        if ($("subPayStatus")) { $("subPayStatus").textContent = "订单已关闭"; $("subPayStatus").className = "badge expired"; }
      }
    } catch (e) { /* 轮询失败不打扰 */ }
  }, 3000);
}
async function subRefreshPay() {
  const no = (S.subOrder || {}).order_no;
  if (!no) return;
  try {
    const d = await api("/api/subscription/order/" + encodeURIComponent(no) + "/refresh", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}),
    });
    if (d.license) { S.license = d.license; renderLicense(S.license); }
    if ((d.order || {}).status === "paid") {
      toast("授权已开通");
      await refreshLicense();
      syncLicenseGate(S.license, false);
      if ($("subPayModal")) $("subPayModal").classList.add("hidden");
    } else {
      toast("暂未查到支付结果，请稍后再试");
    }
  } catch (e) {}
}
function subActivateKey() {
  const key = (($("subLicenseKey") || {}).value || "").trim();
  const tip = $("subActivateTip");
  if (!key) { toast("请输入授权码", true); return; }
  activateLicense(key, $("subActivateBtn"), "subActivateWarn", "subActivateTip").then((ok) => {
    if (ok && tip) { tip.textContent = "激活成功，授权已生效"; tip.className = "sub-tip ok"; }
    if (ok && $("subLicenseKey")) $("subLicenseKey").value = "";
  });
}
function bindSubscription() {
  startSubCampaignRotate();
  document.querySelectorAll(".sub-edition-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const st = S.license || {};
      const curEdition = st.edition;
      if (st.status === "licensed" && curEdition === "team" && b.dataset.edition === "personal") {
        toast("企业版暂不支持降级为进阶版，续费请保持企业版", true);
        document.querySelectorAll(".sub-edition-btn").forEach((x) => x.classList.toggle("active", x.dataset.edition === curEdition));
        return;
      }
      S.subEdition = b.dataset.edition;
      document.querySelectorAll(".sub-edition-btn").forEach((x) => x.classList.toggle("active", x === b));
      subRenderPlans();
      subRenderSummary();
    });
  });
  if ($("subPayBtn")) $("subPayBtn").addEventListener("click", subCreateOrder);
  if ($("subRefreshPay")) $("subRefreshPay").addEventListener("click", subRefreshPay);
  if ($("subCancelPay")) $("subCancelPay").addEventListener("click", () => {
    if (S.subPollTimer) clearInterval(S.subPollTimer); S.subPollTimer = null;
    if ($("subPayModal")) $("subPayModal").classList.add("hidden");
  });
  if ($("subCopyOrder")) $("subCopyOrder").addEventListener("click", () => copyText(($("subOrderNo") || {}).textContent, "订单号已复制"));
  if ($("subActivateBtn")) $("subActivateBtn").addEventListener("click", subActivateKey);
  if ($("subLicenseKey")) $("subLicenseKey").addEventListener("keydown", (e) => { if (e.key === "Enter") subActivateKey(); });
}

/* ---------------- 管理员订单 ---------------- */
function ordersOnEnter() {
  const c = S.cfg || {};
  if ($("setLicenseServer")) $("setLicenseServer").value = c.license_server_url || "";
  if ($("setLicenseAdminToken")) $("setLicenseAdminToken").value = "";
  ordersLoad(1);
  ordersLoadStats();
  ordersLoadPlanConfig();
  ordersLoadPaymentConfig();
}
async function ordersLoadStats() {
  const box = $("ordersStats");
  if (!box) return;
  try {
    const d = await api("/api/admin/orders-stats");
    box.innerHTML = `
      <div class="order-stat"><small>全部订单</small><b>${d.total_orders || 0}</b></div>
      <div class="order-stat"><small>已支付</small><b>${d.paid_orders || 0}</b></div>
      <div class="order-stat"><small>待支付</small><b>${d.pending_orders || 0}</b></div>
      <div class="order-stat revenue"><small>累计收入</small><b>${money(d.revenue_fen)}</b></div>
      <div class="order-stat"><small>有效授权</small><b>${d.active_licenses || 0}</b></div>`;
  } catch (e) { box.innerHTML = ""; }
}
async function ordersLoad(page) {
  const body = $("ordersBody");
  if (!body) return;
  S.ordersPage = page || 1;
  body.innerHTML = `<tr><td colspan="8" class="orders-empty">正在读取订单…</td></tr>`;
  const params = new URLSearchParams({
    q: ($("ordersQ") || {}).value || "",
    status: ($("ordersStatus") || {}).value || "",
    edition: ($("ordersEdition") || {}).value || "",
    plan: ($("ordersPlan") || {}).value || "",
    page: String(S.ordersPage), page_size: String(S.ordersPageSize),
  });
  try {
    const d = await api("/api/admin/orders?" + params.toString());
    S.ordersTotalPages = d.pages || 1;
    if (!d.items || !d.items.length) {
      body.innerHTML = `<tr><td colspan="8" class="orders-empty">暂无订单</td></tr>`;
    } else {
      body.innerHTML = d.items.map((o) => {
        const st = o.status || "pending";
        return `<tr>
          <td class="mono">${esc(o.order_no)}</td>
          <td>${esc(o.edition_name)} · ${esc(o.plan_name)}</td>
          <td><b>${esc(o.amount_text)}</b></td>
          <td><span class="order-status ${esc(st)}">${esc({pending:"待支付",paid:"已支付",closed:"已关闭",refunded:"已退款"}[st] || st)}</span></td>
          <td class="mono">${esc(o.license_key || "—")}</td>
          <td class="mono">${esc(o.machine_id || "—")}</td>
          <td>${esc(o.created_at || "")}</td>
          <td><div class="order-actions">
            <button data-act="detail" data-no="${esc(o.order_no)}">详情</button>
            ${st === "pending" ? `<button class="ok" data-act="confirm" data-no="${esc(o.order_no)}">确认到账</button>` : ""}
            ${st === "pending" ? `<button data-act="close" data-no="${esc(o.order_no)}">关闭</button>` : ""}
          </div></td>
        </tr>`;
      }).join("");
      body.querySelectorAll("button[data-act]").forEach((b) => {
        b.addEventListener("click", () => {
          if (b.dataset.act === "detail") ordersDetail(b.dataset.no);
          if (b.dataset.act === "confirm") ordersConfirm(b.dataset.no);
          if (b.dataset.act === "close") ordersClose(b.dataset.no);
        });
      });
    }
    ordersRenderPager(d.page || S.ordersPage, d.pages || 1, d.total || 0);
  } catch (e) {
    body.innerHTML = `<tr><td colspan="8" class="orders-empty">${esc(e.message || "订单读取失败")}</td></tr>`;
    ordersRenderPager(1, 1, 0);
  }
}
function ordersRenderPager(page, pages, total) {
  const box = $("ordersPager");
  if (!box) return;
  box.innerHTML = `<span>共 ${total} 条 · 第 ${page}/${pages} 页</span>
    <button id="ordersPrev" ${page <= 1 ? "disabled" : ""}>上一页</button>
    <button id="ordersNext" ${page >= pages ? "disabled" : ""}>下一页</button>`;
  if ($("ordersPrev")) $("ordersPrev").addEventListener("click", () => ordersLoad(page - 1));
  if ($("ordersNext")) $("ordersNext").addEventListener("click", () => ordersLoad(page + 1));
}
async function ordersConfirm(no) {
  if (!confirm("确认该订单已到账？确认后将立即签发/续期授权。")) return;
  try {
    const d = await api("/api/admin/orders/" + encodeURIComponent(no) + "/confirm", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}),
    });
    toast(d.message || "已确认到账");
    ordersLoad(S.ordersPage);
    ordersLoadStats();
  } catch (e) {}
}
async function ordersClose(no) {
  if (!confirm("关闭该待支付订单？")) return;
  try {
    await api("/api/admin/orders/" + encodeURIComponent(no) + "/close", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}),
    });
    toast("订单已关闭");
    ordersLoad(S.ordersPage);
    ordersLoadStats();
  } catch (e) {}
}
async function ordersDetail(no) {
  const body = $("orderDetailBody"), actions = $("orderDetailActions");
  if (body) body.innerHTML = "读取中…";
  if (actions) actions.innerHTML = "";
  openModal("modalOrderDetail");
  try {
    const d = await api("/api/admin/orders/" + encodeURIComponent(no));
    const o = d.order || {};
    const rows = [
      ["订单号", o.order_no], ["状态", {pending:"待支付",paid:"已支付",closed:"已关闭",refunded:"已退款"}[o.status] || o.status],
      ["版本 / 年限", `${o.edition_name || ""} / ${o.plan_name || ""}`], ["金额", o.amount_text || money(o.amount_fen)],
      ["授权码", o.license_key || "—"], ["设备码", o.machine_id || "—"], ["支付方式", o.provider || "—"],
      ["支付交易号", o.provider_trade_no || "—"], ["创建时间", o.created_at || "—"], ["支付时间", o.paid_at || "—"],
      ["用户备注", o.buyer_note || "—"],
    ];
    if (o.license) {
      rows.push(["授权状态", o.license.status], ["授权到期", o.license.expire_at || "永久有效"], ["已用席位", `${o.license.seats_used || 0}/${o.license.max_machines || 0}`]);
    }
    if (body) body.innerHTML = rows.map(([k, v]) => `<div class="od-row"><span>${esc(k)}</span><b>${esc(v == null ? "—" : v)}</b></div>`).join("");
    if (actions) {
      actions.innerHTML = `${o.status === "pending" ? `<button class="btn primary" id="odConfirm">确认到账</button>` : ""}
        <button class="btn secondary" data-close="modalOrderDetail">关闭</button>`;
      if ($("odConfirm")) $("odConfirm").addEventListener("click", async () => {
        await ordersConfirm(no);
        closeModal("modalOrderDetail");
      });
    }
  } catch (e) { if (body) body.innerHTML = esc(e.message || "读取失败"); }
}
async function ordersLoadPlanConfig() {
  try {
    const d = await api("/api/admin/order-plans");
    const p = d.plans || {};
    const set = (id, fen) => { if ($(id)) $(id).value = (Number(fen || 0) / 100).toFixed(2).replace(/\.00$/, ""); };
    set("planPro1y", p["1y"] && p["1y"].pro);
    set("planEnt1y", p["1y"] && p["1y"].ent);
  } catch (e) {}
}
async function ordersSavePlanConfig() {
  const map = { planPro1y: ["1y", "pro"], planEnt1y: ["1y", "ent"] };
  const plans = { free: { free: 0, pro: 0, ent: 0 }, "1y": { free: 0, pro: 0, ent: 0 } };
  for (const id of Object.keys(map)) {
    const raw = (($(id) || {}).value || "").trim();
    const yuan = Number(raw);
    if (!raw || !Number.isFinite(yuan) || yuan < 0) { toast("价格填写不正确：" + id, true); return; }
    const [plan, edition] = map[id];
    plans[plan][edition] = Math.round(yuan * 100);
  }
  try {
    await api("/api/admin/order-plans", {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ plans }),
    });
    toast("套餐价格已保存");
    subLoadPlans();
  } catch (e) {}
}
async function ordersLoadPaymentConfig() {
  try {
    const d = await api("/api/admin/order-payment");
    const p = d.payment || {};
    if ($("payProvider")) $("payProvider").value = p.provider || "manual";
    if ($("paySignHeader")) $("paySignHeader").value = p.sign_header || "";
    if ($("payCreateUrl")) $("payCreateUrl").value = p.create_url || "";
    if ($("payQueryUrl")) $("payQueryUrl").value = p.query_url || "";
    if ($("payNotifyUrl")) $("payNotifyUrl").value = p.notify_url || "";
    if ($("payAppId")) $("payAppId").value = p.app_id || "";
    if ($("payMchId")) $("payMchId").value = p.mch_id || "";
    if ($("payApiKey")) $("payApiKey").value = "";
  } catch (e) {}
}
async function ordersSavePaymentConfig() {
  const data = {
    provider: (($("payProvider") || {}).value || "manual").trim(),
    sign_header: (($("paySignHeader") || {}).value || "").trim(),
    create_url: (($("payCreateUrl") || {}).value || "").trim(),
    query_url: (($("payQueryUrl") || {}).value || "").trim(),
    notify_url: (($("payNotifyUrl") || {}).value || "").trim(),
    app_id: (($("payAppId") || {}).value || "").trim(),
    mch_id: (($("payMchId") || {}).value || "").trim(),
  };
  const key = (($("payApiKey") || {}).value || "").trim();
  if (key) data.api_key = key;
  try {
    await api("/api/admin/order-payment", {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
    });
    if ($("payApiKey")) $("payApiKey").value = "";
    toast("支付配置已保存");
  } catch (e) {}
}
function bindOrders() {
  const search = $("ordersSearchBtn");
  if (search) search.addEventListener("click", () => ordersLoad(1));
  ["ordersQ"].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener("keydown", (e) => { if (e.key === "Enter") ordersLoad(1); });
  });
  ["ordersStatus", "ordersEdition", "ordersPlan"].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener("change", () => ordersLoad(1));
  });
  if ($("btnSavePlans")) $("btnSavePlans").addEventListener("click", ordersSavePlanConfig);
  if ($("btnSavePayment")) $("btnSavePayment").addEventListener("click", ordersSavePaymentConfig);
  if ($("btnIssueLicense")) $("btnIssueLicense").addEventListener("click", issueLicense);
  document.querySelectorAll(".issue-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".issue-chip").forEach((x) => x.classList.remove("active"));
      btn.classList.add("active");
      if ($("issueEdition")) $("issueEdition").value = btn.dataset.edition || "pro";
      if ($("issuePlan")) $("issuePlan").value = btn.dataset.plan || "1y";
    });
  });
  if ($("issueCopy")) $("issueCopy").addEventListener("click", () => copyText(($("issueKey") || {}).textContent, "授权码已复制"));
  ["feedbackStatus"].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener("change", () => feedbackLoad(1));
  });
  if ($("btnFeedbackRefresh")) $("btnFeedbackRefresh").addEventListener("click", () => feedbackLoad(1));
  const fq = $("feedbackQ");
  if (fq) fq.addEventListener("keydown", (e) => { if (e.key === "Enter") feedbackLoad(1); });
  const save = $("btnSaveLicenseServer");
  if (save) save.addEventListener("click", async () => {
    const url = (($("setLicenseServer") || {}).value || "").trim().replace(/\/+$/, "");
    const token = (($("setLicenseAdminToken") || {}).value || "").trim();
    const patch = { license_server_url: url, license_server_timeout: 6 };
    if (token) patch.license_admin_token = token;
    try {
      await api("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
      if (S.cfg) { S.cfg.license_server_url = url; S.cfg.license_server_configured = !!url; }
      toast("授权服务配置已保存");
      ordersLoad(1);
      ordersLoadStats();
    } catch (e) {}
  });
}

/* ---------------- 授权码生成器（直签） ---------------- */
async function issueLicense() {
  const ed = ($("issueEdition") || {}).value || "pro";
  const plan = ($("issuePlan") || {}).value || "1y";
  const mid = (($("issueMachine") || {}).value || "").trim().toUpperCase();
  const note = (($("issueNote") || {}).value || "").trim();
  if ($("issueHint")) $("issueHint").textContent = "正在生成…";
  try {
    const d = await api("/api/admin/licenses/issue", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ edition: ed, plan, machine_id: mid, note }),
    });
    const lic = d.license || {};
    if ($("issueKey")) $("issueKey").textContent = lic.license_key || "";
    if ($("issueMeta")) {
      const exp = lic.expire_at ? ("到期 " + lic.expire_at) : "永久有效";
      $("issueMeta").textContent = `${lic.edition_name || ed} · ${lic.plan_name || plan} · ${exp} · ${lic.max_machines || 0} 台设备${lic.machine_id ? (" · 已绑定 " + lic.machine_id) : " · 未绑定设备"}`;
    }
    if ($("issueResult")) $("issueResult").classList.remove("hidden");
    if ($("issueHint")) $("issueHint").textContent = "已签发，可直接发给客户激活";
    toast("授权码已生成");
  } catch (e) {
    if ($("issueHint")) $("issueHint").textContent = e.message || "生成失败";
  }
}

/* ---------------- 用户建议（左侧提交） ---------------- */
async function feedbackSubmit() {
  const box = $("sideFeedbackText");
  const tip = $("sideFeedbackTip");
  const btn = $("sideFeedbackSend");
  const content = ((box || {}).value || "").trim();
  if (!content) {
    if (tip) tip.textContent = "请先写下建议或需求";
    if (box) box.focus();
    return;
  }
  if (btn) { btn.disabled = true; btn.textContent = "发送中…"; }
  if (tip) tip.classList.remove("bad");
  try {
    const d = await api("/api/feedback", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content, page: S.tab || "" }),
    });
    if (box) box.value = "";
    if (tip) { tip.classList.remove("bad"); tip.textContent = d.message || "已发送，感谢你的建议"; }
    toast("已发送，感谢你的反馈");
  } catch (e) {
    if (tip) { tip.classList.add("bad"); tip.textContent = (e.message || "发送失败").slice(0, 60); }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "发送"; }
  }
}

/* ---------------- 用户建议列表（管理员） ---------------- */
function feedbackOnEnter() { feedbackLoad(1); }
async function feedbackLoad(page) {
  const box = $("feedbackList");
  if (!box) return;
  S.feedbackPage = page || 1;
  const params = new URLSearchParams({
    status: ($("feedbackStatus") || {}).value || "",
    q: ($("feedbackQ") || {}).value || "",
    page: String(S.feedbackPage), page_size: "20",
  });
  box.innerHTML = `<div class="feedback-empty">正在读取…</div>`;
  try {
    const d = await api("/api/admin/feedback?" + params.toString());
    const items = d.items || [];
    if ($("feedbackCount")) $("feedbackCount").textContent = `共 ${d.total || 0} 条`;
    if ($("feedbackEmpty")) $("feedbackEmpty").classList.toggle("hidden", !!items.length);
    box.innerHTML = items.map((x) => {
      const st = x.status || "new";
      const name = [x.edition_name, x.plan_name].filter(Boolean).join(" · ") || "未激活用户";
      return `<div class="feedback-item ${st}">
        <div class="feedback-item-top">
          <b>${esc(name)}</b>
          <span class="feedback-badge ${st}">${esc({new:"未处理",read:"已读",done:"已处理"}[st] || st)}</span>
          <span class="feedback-time">${esc(x.created_at || "")}</span>
        </div>
        <div class="feedback-content">${esc(x.content || "")}</div>
        <div class="feedback-meta">设备码 <b class="mono">${esc(x.machine_id || "—")}</b>${x.page ? (" · 来自 " + esc(x.page)) : ""}${x.contact ? (" · 联系 " + esc(x.contact)) : ""}</div>
        <div class="feedback-actions">
          ${st !== "done" ? `<button data-act="done" data-id="${x.id}">标记已处理</button>` : `<button data-act="new" data-id="${x.id}">恢复未处理</button>`}
          <button data-act="delete" data-id="${x.id}" class="danger">删除</button>
        </div>
      </div>`;
    }).join("");
    box.querySelectorAll("button[data-act]").forEach((b) => {
      b.addEventListener("click", () => feedbackAction(b.dataset.act, b.dataset.id));
    });
    feedbackRenderPager(d.page || 1, d.pages || 1, d.total || 0);
  } catch (e) {
    box.innerHTML = `<div class="feedback-empty">${esc(e.message || "读取失败")}</div>`;
    feedbackRenderPager(1, 1, 0);
  }
}
function feedbackRenderPager(page, pages, total) {
  const box = $("feedbackPager");
  if (!box) return;
  box.innerHTML = `<span>共 ${total} 条 · 第 ${page}/${pages} 页</span>
    <button id="feedbackPrev" ${page <= 1 ? "disabled" : ""}>上一页</button>
    <button id="feedbackNext" ${page >= pages ? "disabled" : ""}>下一页</button>`;
  if ($("feedbackPrev")) $("feedbackPrev").addEventListener("click", () => feedbackLoad(page - 1));
  if ($("feedbackNext")) $("feedbackNext").addEventListener("click", () => feedbackLoad(page + 1));
}
async function feedbackAction(act, id) {
  if (act === "delete") {
    if (!confirm("删除这条用户建议？")) return;
    try {
      await api("/api/admin/feedback/" + id, { method: "DELETE" });
      toast("已删除");
      feedbackLoad(S.feedbackPage || 1);
    } catch (e) {}
    return;
  }
  try {
    await api("/api/admin/feedback/" + id + "/status", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status: act === "done" ? "done" : "new" }),
    });
    feedbackLoad(S.feedbackPage || 1);
  } catch (e) {}
}

function applyResByModel() {
  const m = $("setVideoModel").value;
  const no480 = (m === "wan2.6-i2v-flash" || m === "wan2.6-i2v");
  [$("setRes"), $("resolutionSelect")].forEach((sel) => {
    const opt = sel.querySelector('option[value="480P"]');
    if (opt) opt.disabled = no480;
    if (no480 && sel.value === "480P") sel.value = "720P";
  });
}

function bindStatic() {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.tab));
  });
  document.querySelectorAll("[data-go]").forEach((b) => {
    b.addEventListener("click", () => switchTab(b.dataset.go));
  });
  document.querySelectorAll("[data-close]").forEach((b) => {
    b.addEventListener("click", () => closeModal(b.dataset.close));
  });
  // 新建形象弹窗
  $("btnNewAvatar").addEventListener("click", () => openModal("modalNewAvatar"));
  document.querySelectorAll("#modalNewAvatar .seg-btn").forEach((b) => {
    b.addEventListener("click", () => {
      document.querySelectorAll("#modalNewAvatar .seg-btn").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      $("seg-up").classList.toggle("hidden", b.dataset.seg !== "up");
      $("seg-ai").classList.toggle("hidden", b.dataset.seg !== "ai");
    });
  });
  // 上传
  const drop = $("dropZone");
  drop.addEventListener("click", () => $("upFile").click());
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault(); drop.classList.remove("over");
    if (e.dataTransfer.files.length) handleUpFile(e.dataTransfer.files[0]);
  });
  $("upFile").addEventListener("change", (e) => e.target.files.length && handleUpFile(e.target.files[0]));
  $("upPreviewClear").addEventListener("click", () => clearUpPreview());
  $("btnUploadAvatar").addEventListener("click", uploadAvatar);
  $("btnAiAvatar").addEventListener("click", aiGenerateAvatar);
  // 编辑 / 重新生成
  $("btnEditSave").addEventListener("click", saveEdit);
  $("btnRegenGo").addEventListener("click", startRegen);
  $("confirmOk").addEventListener("click", () => { if (S.confirmCb) { S.confirmCb(); S.confirmCb = null; } closeModal("modalConfirm"); });
  // 生成视频
  $("createText").addEventListener("input", onTextInput);
  $("voiceSelect").addEventListener("change", onVoiceChange);
  $("durationSelect").addEventListener("change", onTextInput);
  $("btnGenerate").addEventListener("click", generateVideo);
  $("setVideoModel").addEventListener("change", applyResByModel);
  // 音频双模式：默认上传音频驱动；文案合成语音为单独订阅功能
  $("modeTts").addEventListener("click", () => setAudioMode("tts"));
  $("modeAudio").addEventListener("click", () => setAudioMode("audio"));
  const audioDrop = $("audioDrop");
  audioDrop.addEventListener("click", () => $("audioFile").click());
  audioDrop.addEventListener("dragover", (e) => { e.preventDefault(); audioDrop.classList.add("over"); });
  audioDrop.addEventListener("dragleave", () => audioDrop.classList.remove("over"));
  audioDrop.addEventListener("drop", (e) => {
    e.preventDefault(); audioDrop.classList.remove("over");
    if (e.dataTransfer.files.length) handleAudioFile(e.dataTransfer.files[0]);
  });
  $("audioFile").addEventListener("change", (e) => e.target.files.length && handleAudioFile(e.target.files[0]));
  // 音色库
  $("btnNewVoice").addEventListener("click", openVoiceModal);
  const voiceDrop = $("voiceDrop");
  voiceDrop.addEventListener("click", () => $("voiceFiles").click());
  voiceDrop.addEventListener("dragover", (e) => { e.preventDefault(); voiceDrop.classList.add("over"); });
  voiceDrop.addEventListener("dragleave", () => voiceDrop.classList.remove("over"));
  voiceDrop.addEventListener("drop", (e) => {
    e.preventDefault(); voiceDrop.classList.remove("over");
    if (e.dataTransfer.files.length) handleVoiceFiles(e.dataTransfer.files);
  });
  $("voiceFiles").addEventListener("change", (e) => e.target.files.length && handleVoiceFiles(e.target.files));
  $("btnCreateVoice").addEventListener("click", createVoice);
  $("btnVoiceEditSave").addEventListener("click", saveVoiceRename);
  // 视频库文件夹导航 / 多选
  if ($("libRootOpen")) $("libRootOpen").addEventListener("click", () => openLibraryFolder(""));
  if ($("libRootChange")) $("libRootChange").addEventListener("click", changeLibraryRoot);
  if ($("libNewFolder")) $("libNewFolder").addEventListener("click", createLibraryFolder);
  $("libDeleteSel").addEventListener("click", libDeleteSelected);
  $("libPublishSel").addEventListener("click", libPublishSelected);
  // 设置
  $("setVideoModel").addEventListener("change", fillDurationSelect);
  $("setProvider").addEventListener("change", () => applyProviderUI($("setProvider").value));
  $("setTtsRate").addEventListener("input", () => { $("setRateVal").textContent = Number($("setTtsRate").value).toFixed(1); });
  $("btnSaveCfg").addEventListener("click", saveConfig);
  $("btnTestCfg").addEventListener("click", testConfig);
  if ($("sideFeedbackSend")) $("sideFeedbackSend").addEventListener("click", feedbackSubmit);
  if ($("sideFeedbackText")) $("sideFeedbackText").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); feedbackSubmit(); }
  });
  // 弹窗遮罩点击关闭（授权锁窗 data-locked 不可关闭）
  document.querySelectorAll(".modal-mask").forEach((m) => {
    m.addEventListener("click", (e) => { if (e.target === m && !m.dataset.locked) m.classList.add("hidden"); });
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") document.querySelectorAll(".modal-mask:not(.hidden)").forEach((m) => {
      if (!m.dataset.locked) m.classList.add("hidden");
    });
  });
}

function applyFeatureVisibility() {
  document.querySelectorAll('[data-feature="digital-human"]').forEach((el) => {
    el.classList.toggle("hidden", HIDE_DIGITAL_HUMAN);
  });
  if (HIDE_DIGITAL_HUMAN && (S.tab === "avatars" || S.tab === "create")) switchTab("mix");
}

/* 声音克隆是否可用：免费版不支持，进阶版 / 企业版支持（实现见顶部 voiceCloneAllowed） */

function switchTab(tab, opts) {
  if (HIDE_DIGITAL_HUMAN && (tab === "avatars" || tab === "create")) tab = "mix";
  // 到期是软锁：允许进视频库、设置、订购和浏览，写操作由后端/按钮拦截
  const isAdmin = !!(S.cfg && S.cfg.admin_mode);
  if ((tab === "orders" || tab === "admin" || tab === "feedback" || tab === "dashboard") && !isAdmin) {
    toast("请先进入管理员模式", true);
    return;
  }
  // 音色库允许免费版进入浏览系统音色，克隆入口在页面内单独拦截
  S.tab = tab;
  if (tab !== "voices") {
    document.querySelectorAll(".sys-voice-audio").forEach((a) => a.pause());
  }
  document.body.classList.toggle("tab-mix", tab === "mix");
  document.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === "tab-" + tab));
  const titles = {
    mix: ["超级视频混剪", "多维度混剪，批量出片"],
    library: ["视频库", "按文件夹查看与管理视频，可直接发布或删除"],
    publish: ["发布", "多平台批量发布：选视频 + 勾平台 → 排队自动发布到抖音/小红书/B站/视频号/头条号"],
    avatars: ["数字人形象管理", "管理你的数字人形象，可生成、修改、重新生成与删除"],
    voices: ["音色库", "系统音色可直接使用；克隆自己的音色属于进阶版 / 企业版功能"],
    create: ["数字人生成视频", "选择形象，输入文案或上传音频，一键生成数字人口播视频"],
    settings: ["设置", "授权信息、软件更新、视频保存位置（管理员入口在页面底部）"],
    subscribe: ["软件订购", "免费版 1 台 · 进阶版 399 元/年 · 企业版 1299 元/年 6 台 · 续费按原到期日顺延"],
    orders: ["订单管理", "查看用户订单、支付状态与授权码，支持搜索、筛选和手动补单"],
    dashboard: ["数据看板", "营收、用户、使用时长与功能调用，全部由用户端自动上报汇总"],
    feedback: ["用户建议", "查看用户从软件左侧直接提交的建议与功能需求"],
    admin: ["管理员设置", "接入参数、语音合成、生成引擎、形象生成与出厂配置（普通用户端不显示）"],
  };
  $("pageTitle").textContent = titles[tab][0];
  $("pageSub").textContent = titles[tab][1];
  if (tab === "library") loadVideos();
  if (tab === "voices") loadVoices();
  if (tab === "create") renderPicker();
  if (tab === "mix") mixOnEnter();
  if (tab === "publish") publishOnEnter();
  if (tab === "subscribe") subOnEnter();
  if (tab === "orders") ordersOnEnter();
  if (tab === "dashboard") dashboardOnEnter();
  if (tab === "feedback") feedbackOnEnter();
}

function openModal(id) { $(id).classList.remove("hidden"); }
function closeModal(id) { $(id).classList.add("hidden"); }

function applyStatePills() {
  const c = S.cfg;
  const keyPill = $("pillKey");
  if (c.has_key) {
    keyPill.innerHTML = `<span class="pill-dot green"></span>API Key 已配置 <b>${esc(c.key_masked)}</b>`;
  } else {
    keyPill.innerHTML = `<span class="pill-dot red"></span>API Key 未配置`;
  }
  const modePill = $("pillMode");
  if (c.demo_mode) {
    modePill.innerHTML = `<span class="pill-dot amber"></span>模拟模式`;
    $("demoBanner").classList.remove("hidden");
  } else {
    modePill.innerHTML = c.has_key
      ? `<span class="pill-dot green"></span>真实 API · 已就绪`
      : `<span class="pill-dot amber"></span>真实 API · 待配置 Key`;
    $("demoBanner").classList.add("hidden");
  }
}

/* ---------------- 形象管理 ---------------- */
async function loadAvatars() {
  const d = await api("/api/avatars");
  S.avatars = d.avatars || [];
  $("pillCount").textContent = S.avatars.length;
  renderAvatars();
  renderPicker();
}

function renderAvatars() {
  const grid = $("avatarGrid");
  const limit = Number($("pillLimit").textContent || 10);
  let html = "";
  S.avatars.forEach((a) => {
    const sub = a.source === "ai" ? "AI 生成" : "上传图片";
    html += `
      <div class="avatar-card" data-id="${esc(a.id)}" title="点击选中生成">
        <img class="thumb" src="/${esc(a.image)}" alt="${esc(a.name)}" loading="lazy">
        <span class="badge-src">${sub}</span>
        <div class="meta"><div class="nm">${esc(a.name)}</div><div class="sub">${esc(a.voice || "未绑定音色")}</div></div>
        <div class="ops">
          <button class="op-btn gen" data-act="use" data-id="${esc(a.id)}"><svg><use href="#i-video"/></svg><span class="tip">生成视频</span></button>
          <button class="op-btn" data-act="edit" data-id="${esc(a.id)}"><svg><use href="#i-edit"/></svg><span class="tip">编辑</span></button>
          <button class="op-btn" data-act="regen" data-id="${esc(a.id)}"><svg><use href="#i-refresh"/></svg><span class="tip">重新生成</span></button>
          <button class="op-btn del" data-act="del" data-id="${esc(a.id)}"><svg><use href="#i-trash"/></svg><span class="tip">删除</span></button>
        </div>
      </div>`;
  });
  if (S.avatars.length < limit) {
    html += `<div class="avatar-add" id="cardAdd">
      <svg><use href="#i-plus"/></svg><span class="txt">新建形象</span>
      <span class="small" style="font-size:11px">${S.avatars.length}/${limit}</span>
    </div>`;
  }
  if (!html) {
    html = `<div class="empty-state" style="grid-column:1/-1">
      <svg><use href="#i-user"/></svg>
      <h3>还没有数字人形象</h3>
      <p>点击「新建形象」上传一张正面人像照片，或使用 AI 生成形象。<br>形象上限 ${limit} 个，创建后自动保存。</p>
    </div>`;
  }
  grid.innerHTML = html;
  const add = $("cardAdd");
  if (add) add.addEventListener("click", () => openModal("modalNewAvatar"));
  grid.querySelectorAll(".avatar-card").forEach((card) => {
    card.addEventListener("click", () => {
      S.selectedId = card.dataset.id;
      switchTab("create");
      renderPicker();
    });
  });
  grid.querySelectorAll(".op-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const { act, id } = btn.dataset;
      if (act === "use") { S.selectedId = id; switchTab("create"); renderPicker(); }
      else if (act === "edit") openEdit(id);
      else if (act === "regen") openRegen(id);
      else if (act === "del") askDeleteAvatar(id);
    });
  });
}

function renderPicker() {
  const box = $("avatarPicker");
  const empty = $("pickerEmpty");
  if (!S.avatars.length) {
    box.innerHTML = "";
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");
  if (!S.selectedId || !S.avatars.some((a) => a.id === S.selectedId)) {
    S.selectedId = S.avatars[0].id;
  }
  let html = "";
  S.avatars.forEach((a) => {
    const active = a.id === S.selectedId ? "active" : "";
    html += `<div class="picker-item ${active}" data-id="${esc(a.id)}">
      <img src="/${esc(a.image)}" alt="${esc(a.name)}" loading="lazy">
      <span class="nm">${esc(a.name)}</span>
    </div>`;
  });
  box.innerHTML = html;
  box.querySelectorAll(".picker-item").forEach((el) => {
    el.addEventListener("click", () => {
      S.selectedId = el.dataset.id;
      renderPicker();
    });
  });
}

/* ---------------- 新建形象：上传 ---------------- */
let upFileData = null;
function handleUpFile(file) {
  if (!file) return;
  const ext = (file.name || "").split(".").pop().toLowerCase();
  if (!["jpg", "jpeg", "png", "webp", "bmp"].includes(ext)) { toast("仅支持 JPG/PNG/WEBP/BMP 图片", true); return; }
  if (file.size > 20 * 1024 * 1024) { toast("图片不能超过 20MB", true); return; }
  upFileData = file;
  $("upPreview").src = URL.createObjectURL(file);
  $("upPreviewRow").classList.remove("hidden");
  $("dropZone").classList.add("hidden");
}
function clearUpPreview() {
  upFileData = null;
  $("upPreview").src = "";
  $("upPreviewRow").classList.add("hidden");
  $("dropZone").classList.remove("hidden");
  $("upFile").value = "";
}
async function uploadAvatar() {
  if (!upFileData) { toast("请先选择图片", true); return; }
  const fd = new FormData();
  fd.append("file", upFileData);
  fd.append("name", $("upName").value.trim() || "我的形象");
  const btn = $("btnUploadAvatar"); btn.disabled = true;
  try {
    await api("/api/avatars/upload", { method: "POST", body: fd });
    toast("形象创建成功，已保存");
    clearUpPreview();
    $("upName").value = "";
    closeModal("modalNewAvatar");
    await loadAvatars();
  } catch (e) { /* toast */ }
  btn.disabled = false;
}

/* ---------------- 新建形象：AI 生成 ---------------- */
async function aiGenerateAvatar() {
  const prompt = $("aiPrompt").value.trim();
  if (!prompt) { toast("请填写形象描述（提示词）", true); return; }
  $("aiWarn").textContent = "";
  const btn = $("btnAiAvatar"); btn.disabled = true;
  try {
    const d = await api("/api/avatars/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt, name: $("aiName").value.trim() || "AI形象" }),
    });
    toast("已提交 AI 生成任务，请稍候…");
    await pollAvatarJob(d.job_id, "形象生成完成");
    $("aiPrompt").value = ""; $("aiName").value = "";
    closeModal("modalNewAvatar");
    await loadAvatars();
  } catch (e) {
    if (e.message && e.message.includes("上限")) $("aiWarn").textContent = e.message;
  }
  btn.disabled = false;
}

function pollAvatarJob(jobId, okMsg) {
  return new Promise((resolve) => {
    const timer = setInterval(async () => {
      try {
        const d = await api(`/api/avatars/jobs/${jobId}`);
        const j = d.job;
        if (j.status === "done") { clearInterval(timer); toast(okMsg); resolve(); }
        else if (j.status === "failed") {
          clearInterval(timer);
          toast("生成失败：" + (j.error || "未知错误"), true);
          resolve();
        }
      } catch (e) { clearInterval(timer); resolve(); }
    }, 2000);
  });
}

/* ---------------- 编辑 / 重新生成 / 删除 ---------------- */
function openEdit(id) {
  const a = S.avatars.find((x) => x.id === id);
  if (!a) return;
  S.editId = id;
  $("editName").value = a.name || "";
  $("editVoice").value = a.voice || "";
  openModal("modalEdit");
}
async function saveEdit() {
  if (!S.editId) return;
  try {
    await api(`/api/avatars/${S.editId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("editName").value.trim(), voice: $("editVoice").value.trim() }),
    });
    toast("已保存");
    closeModal("modalEdit");
    await loadAvatars();
  } catch (e) { /* toast */ }
}
function openRegen(id) {
  const a = S.avatars.find((x) => x.id === id);
  if (!a) return;
  S.regenId = id;
  $("regenPrompt").value = a.prompt || "";
  openModal("modalRegen");
}
async function startRegen() {
  if (!S.regenId) return;
  const btn = $("btnRegenGo"); btn.disabled = true;
  try {
    const d = await api(`/api/avatars/${S.regenId}/regenerate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ prompt: $("regenPrompt").value.trim() }),
    });
    toast("已提交重新生成任务…");
    closeModal("modalRegen");
    await pollAvatarJob(d.job_id, "形象已重新生成");
    await loadAvatars();
  } catch (e) { /* toast */ }
  btn.disabled = false;
}
function askDeleteAvatar(id) {
  const a = S.avatars.find((x) => x.id === id);
  if (!a) return;
  $("confirmTitle").textContent = "删除形象";
  $("confirmMsg").textContent = `确定删除形象「${a.name}」吗？删除后无法恢复。已生成的视频不受影响。`;
  S.confirmCb = async () => {
    try { await api(`/api/avatars/${id}`, { method: "DELETE" }); toast("已删除"); await loadAvatars(); } catch (e) {}
  };
  openModal("modalConfirm");
}

/* ---------------- 音色库 ---------------- */
function allVoiceOptions() {
  return S.voiceOptions.map((v) => ({ ...v, group: "system" })).concat(S.customVoices.map((v) => ({ id: v.voice_id, name: v.name, group: "custom" })));
}
function fillVoiceSelects() {
  const custom = S.customVoices.map((v) => `<option value="${esc(v.voice_id)}">${esc(v.name)}（我的音色）</option>`).join("");
  const sys = S.voiceOptions.map((v) => `<option value="${esc(v.id)}">${esc(v.name)}</option>`).join("");
  $("voiceSelect").innerHTML = `<option value="">跟随默认音色（${esc(S.cfg ? S.cfg.tts_voice : "")}）</option>` +
    (custom ? `<optgroup label="我的音色">${custom}</optgroup>` : "") +
    (sys ? `<optgroup label="系统音色">${sys}</optgroup>` : "") +
    `<option value="__custom__">自定义音色 ID…</option>`;
  $("setTtsVoice").innerHTML = custom + sys;
  const dl = $("voiceList");
  dl.innerHTML = allVoiceOptions().map((v) => `<option value="${esc(v.id)}"></option>`).join("");
}
function onVoiceChange() {
  let custom = $("voiceCustom");
  if ($("voiceSelect").value === "__custom__") {
    if (!custom) {
      custom = document.createElement("input");
      custom.id = "voiceCustom";
      custom.className = "input";
      custom.placeholder = "填写音色 ID，如复刻音色 voice-clone-xxx";
      custom.style.marginTop = "10px";
      $("voiceSelect").parentElement.appendChild(custom);
    }
    custom.classList.remove("hidden");
  } else if (custom) {
    custom.classList.add("hidden");
  }
}
async function loadVoices() {
  try {
    const d = await api("/api/voices");
    S.customVoices = d.voices || [];
    $("voiceCount").textContent = S.customVoices.length;
    renderVoices();
    fillVoiceSelects();
  } catch (e) {}
}
function setVoicePreviewState(btn, playing) {
  if (!btn) return;
  btn.classList.toggle("playing", playing);
  const txt = btn.querySelector("span");
  if (txt) txt.textContent = playing ? "暂停" : "试听";
  const use = btn.querySelector("use");
  if (use) use.setAttribute("href", playing ? "#i-pause" : "#i-play");
}
function renderVoices() {
  const grid = $("voiceGrid");
  const limit = S.voiceLimit || 0;
  let html = "";
  S.customVoices.forEach((v) => {
    html += `
      <div class="voice-card" data-id="${esc(v.id)}">
        <span class="voice-ic"><svg><use href="#i-mic"/></svg></span>
        <div class="vmeta">
          <div class="nm">${esc(v.name)}</div>
          <div class="sub">专属音色</div>
          <div class="sub2">${esc(v.created_at)}</div>
        </div>
        <div class="ops">
          <button class="op-btn" data-act="edit" data-id="${esc(v.id)}"><svg><use href="#i-edit"/></svg><span class="tip">重命名</span></button>
          <button class="op-btn del" data-act="del" data-id="${esc(v.id)}"><svg><use href="#i-trash"/></svg><span class="tip">删除</span></button>
        </div>
      </div>`;
  });
  if (!limit || S.customVoices.length < limit) {
    html += `<div class="voice-add" id="voiceAdd">
      <svg><use href="#i-plus"/></svg><span class="txt">新建音色</span>
      <span class="small" style="font-size:11px">已保存 ${S.customVoices.length} 个 · 数量不限</span>
    </div>`;
  }
  if (!html) {
    html = `<div class="empty-state" style="grid-column:1/-1">
      <svg><use href="#i-mic"/></svg>
      <h3>还没有专属音色</h3>
      <p>点击「新建音色」上传你的录音，直接克隆专属音色。<br>音色数量不限，创建后自动保存，不额外收费。</p>
    </div>`;
  }
  grid.innerHTML = html;
  const add = $("voiceAdd");
  if (add) add.addEventListener("click", openVoiceModal);
  grid.querySelectorAll(".op-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const { act, id } = btn.dataset;
      if (act === "edit") openVoiceEdit(id);
      else if (act === "del") askDeleteVoice(id);
    });
  });
  const sysGrid = $("systemVoiceGrid");
  sysGrid.innerHTML = S.voiceOptions.map((v) => `
    <div class="sys-voice-row">
      <span class="voice-ic sys"><svg><use href="#i-mic"/></svg></span>
      <div class="vmeta"><div class="nm">${esc(v.name)}</div><div class="sub">系统音色</div></div>
      ${v.preview ? `<button class="sys-voice-play" type="button" title="试听"><svg><use href="#i-play"/></svg><span>试听</span></button><audio class="sys-voice-audio" preload="none" src="${esc(v.preview)}"></audio>` : ""}
    </div>`).join("") || `<div class="empty-state" style="grid-column:1/-1">暂无系统音色数据</div>`;
  sysGrid.querySelectorAll(".sys-voice-play").forEach((btn) => {
    const row = btn.closest(".sys-voice-row");
    const audio = row ? row.querySelector(".sys-voice-audio") : null;
    if (!audio) return;
    btn.addEventListener("click", async () => {
      if (!audio.paused) { audio.pause(); return; }
      sysGrid.querySelectorAll(".sys-voice-audio").forEach((a) => {
        if (a !== audio) { a.pause(); a.currentTime = 0; }
      });
      sysGrid.querySelectorAll(".sys-voice-play").forEach((b) => {
        if (b !== btn) setVoicePreviewState(b, false);
      });
      if (audio.ended) audio.currentTime = 0;
      try {
        await audio.play();
        setVoicePreviewState(btn, true);
      } catch (e) {
        setVoicePreviewState(btn, false);
        toast("试听加载失败，请稍后重试", true);
      }
    });
    audio.addEventListener("pause", () => setVoicePreviewState(btn, false));
    audio.addEventListener("ended", () => setVoicePreviewState(btn, false));
  });
}
function openVoiceModal() {
  if (!voiceCloneAllowed()) {
    toast("声音克隆属于进阶版 / 企业版功能，升级后即可克隆自己的音色", true);
    return;
  }
  S.voiceFilesArr = [];
  $("voiceFileList").innerHTML = "";
  $("voiceFileList").classList.add("hidden");
  $("voiceName").value = "";
  $("voiceRefText").value = "";
  $("voiceWarn").textContent = "";
  $("voiceFiles").value = "";
  openModal("modalNewVoice");
}
function handleVoiceFiles(files) {
  const arr = [];
  const list = $("voiceFileList");
  for (const f of files) {
    const ext = (f.name || "").split(".").pop().toLowerCase();
    const okExt = ["wav", "mp3", "m4a", "aac", "ogg", "flac", "amr", "pcm"].includes(ext);
    if (!okExt) { toast("不支持格式：" + f.name, true); continue; }
    if (f.size > 50 * 1024 * 1024) { toast("单个录音不能超过 50MB：" + f.name, true); continue; }
    arr.push(f);
  }
  if (arr.length > 5) { toast("一次最多选择 5 个录音文件", true); arr.length = 5; }
  S.voiceFilesArr = arr;
  list.innerHTML = arr.map((f) => `<div class="file-item"><svg><use href="#i-clip"/></svg><span>${esc(f.name)}</span><em>${(f.size / 1048576).toFixed(2)} MB</em></div>`).join("");
  list.classList.toggle("hidden", !arr.length);
  if (arr.length) $("voiceDrop").classList.add("hidden");
}
async function createVoice() {
  const files = S.voiceFilesArr;
  if (!files.length) { $("voiceWarn").textContent = "请先选择录音文件。"; return; }
  const name = $("voiceName").value.trim() || "我的音色";
  const refText = $("voiceRefText").value.trim();
  $("voiceWarn").textContent = "";
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f));
  fd.append("name", name);
  fd.append("ref_text", refText);
  const btn = $("btnCreateVoice"); btn.disabled = true;
  btn.textContent = "正在克隆音色…（首次使用约 1 分钟）";
  try {
    await api("/api/voices", { method: "POST", body: fd });
    toast("音色创建成功，已保存到音色库");
    closeModal("modalNewVoice");
    await loadVoices();
  } catch (e) {
    $("voiceWarn").textContent = e.message || "创建失败";
  }
  btn.disabled = false;
  btn.innerHTML = `<svg><use href="#i-spark"/></svg>创建音色`;
}
function openVoiceEdit(id) {
  const v = S.customVoices.find((x) => x.id === id);
  if (!v) return;
  S.editVoiceId = id;
  $("voiceEditName").value = v.name || "";
  openModal("modalVoiceEdit");
}
async function saveVoiceRename() {
  if (!S.editVoiceId) return;
  try {
    await api(`/api/voices/${S.editVoiceId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("voiceEditName").value.trim() }),
    });
    toast("已保存");
    closeModal("modalVoiceEdit");
    await loadVoices();
  } catch (e) { /* toast */ }
}
function askDeleteVoice(id) {
  const v = S.customVoices.find((x) => x.id === id);
  if (!v) return;
  $("confirmTitle").textContent = "删除音色";
  $("confirmMsg").textContent = `确定删除音色「${v.name}」吗？对应的录音样本会一并删除。`;
  S.confirmCb = async () => {
    try { await api(`/api/voices/${id}`, { method: "DELETE" }); toast("已删除"); await loadVoices(); } catch (e) {}
  };
  openModal("modalConfirm");
}

/* ---------------- 生成视频页 ---------------- */
function setAudioMode(mode) {
  if (mode === "tts" && !TEMP_HIDE_SUB_PROMPTS) { showTtsPaidNotice(); return; }
  S.audioMode = mode;
  $("modeTts").classList.toggle("active", mode === "tts");
  $("modeAudio").classList.toggle("active", mode === "audio");
  $("ttsPanel").classList.toggle("hidden", mode !== "tts");
  $("audioPanel").classList.toggle("hidden", mode !== "audio");
  const step1 = document.querySelector("#steps .step[data-s='1'] .step-num");
  const step1Label = document.querySelector("#steps .step[data-s='1']");
  if (step1Label) step1Label.childNodes[1].textContent = mode === "audio" ? " 音频准备" : " 语音合成";
}
async function handleAudioFile(file) {
  if (!file) return;
  const ext = (file.name || "").split(".").pop().toLowerCase();
  if (ext === "m4a" || ext === "aac" || ext === "ogg" || ext === "flac" || ext === "amr" || ext === "pcm") { toast("音频需为 wav 或 mp3 格式：" + file.name + " 请先转成 wav/mp3（剪映/格式工厂可一键导出）", true); return; }
  if (!["wav", "mp3"].includes(ext)) { toast("不支持该音频格式，请使用 wav 或 mp3", true); return; }
  if (file.size > 50 * 1024 * 1024) { toast("音频不能超过 50MB", true); return; }
  const fd = new FormData();
  fd.append("file", file);
  toast("正在上传音频…");
  try {
    const d = await api("/api/upload-audio", { method: "POST", body: fd });
    S.audioRel = d.rel || "";
    S.audioName = file.name;
    $("audioDropText").textContent = "已上传：" + file.name;
    $("audioDrop").classList.add("picked");
    toast("音频上传成功");
  } catch (e) { /* toast */ }
}
function fillDurationSelect() {
  const dur = $("durationSelect");
  if (!dur) return;
  const model = S.cfg ? S.cfg.video_model : "wan2.5-i2v-preview";
  const opts = S.durationOptions.map((x) => `<option value="${x}" ${Number(x) === Number(S.cfg && S.cfg.video_duration) ? "selected" : ""}>${x} 秒</option>`).join("");
  dur.innerHTML = opts;
  const sd = $("setDuration");
  if (sd) sd.innerHTML = opts;
  if ($("durationWarn")) onTextInput();
}
function onTextInput() {
  const text = $("createText").value;
  $("charCount").textContent = `${text.length} 字`;
  const est = Math.max(1, Math.round(text.length / 4.5));
  const dur = Number($("durationSelect") ? $("durationSelect").value : 10);
  $("estHint").textContent = `预计朗读约 ${est} 秒`;
  const warn = $("durationWarn");
  if (text && est > dur) {
    warn.textContent = `提示：预计朗读 ${est} 秒，超出视频时长 ${dur} 秒，超出部分会被截断。建议精简文案或调大视频时长。`;
  } else warn.textContent = "";
}
async function generateVideo() {
  const avatarId = S.selectedId;
  if (!avatarId) { toast("请先选择一个形象", true); return; }
  const payload = {
    avatar_id: avatarId,
    audio_mode: S.audioMode,
    duration: Number($("durationSelect").value),
    resolution: $("resolutionSelect").value,
    subtitle: $("subtitleSwitch").checked,
  };
  if (S.audioMode === "audio") {
    const urlInput = $("audioUrlInput").value.trim();
    if (!S.audioRel && !urlInput) { toast("请上传音频文件，或填写音频公网 URL", true); return; }
    payload.audio_rel = S.audioRel || "";
    payload.audio_url = urlInput;
  } else {
    const text = $("createText").value.trim();
    if (!text) { toast("请输入文案", true); return; }
    if (text.length > 2000) { toast("文案过长（最多 2000 字）", true); return; }
    payload.text = text;
    let voice = $("voiceSelect").value;
    if (voice === "__custom__") voice = ($("voiceCustom") ? $("voiceCustom").value : "").trim();
    payload.voice = voice || undefined;
  }
  const btn = $("btnGenerate"); btn.disabled = true;
  try {
    const r = await fetch("/api/videos/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json().catch(() => ({}));
    if (!d.ok) {
      if (d.code === "TrialExpired" || d.code === "LicenseExpired" || d.code === "FeatureLocked") {
        const lh = $("licenseHint");
        if (lh) {
          lh.hidden = false;
          const t = $("licenseHintTitle"), tx = $("licenseHintText");
          if (t) t.textContent = "授权已到期";
          if (tx) tx.textContent = d.message || "授权已到期。视频库仍可查看，续费后恢复生成。";
        }
        refreshLicense();
        showRenewPrompt();
      } else {
        showSysError(d.message || d.error || "生成失败");
      }
      return;
    }
    $("genResult").classList.remove("hidden");
    $("genResult").scrollIntoView({ behavior: "smooth", block: "nearest" });
    pollVideo(d.video.id);
  } catch (e) { /* toast already shown */ }
  btn.disabled = false;
}

function renderSteps(status, stage) {
  const map = { queued: 0, tts: 1, video_submitted: 2, video_running: 3, done: 4, failed: 0, demo: 4 };
  const step = map[status] || 0;
  document.querySelectorAll("#steps .step").forEach((s, i) => {
    s.className = "step" + (i < step ? " done" : i === step ? " on" : "");
  });
  const pct = status === "done" || status === "demo" ? 100 : status === "video_running" ? 55 : status === "video_submitted" ? 35 : status === "tts" ? 20 : 5;
  $("progressBar").style.width = pct + "%";
  $("stageText").textContent = stage || "";
}
function pollVideo(id) {
  clearInterval(S.videoTimers[id]);
  S.videoTimers[id] = setInterval(async () => {
    try {
      const d = await api(`/api/videos/${id}`);
      const v = d.video;
      renderSteps(v.status, v.stage);
      if (v.status === "done" || v.status === "demo" || v.status === "failed") {
        clearInterval(S.videoTimers[id]);
        renderVideoResult(v);
        loadVideos();
      }
    } catch (e) { clearInterval(S.videoTimers[id]); }
  }, 2500);
}
function saveLocal(rel) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.save_file) {
    window.pywebview.api.save_file(rel).then((msg) => toast("" + msg));
  } else {
    const a = document.createElement("a");
    a.href = "/" + rel;
    a.download = rel.split("/").pop();
    document.body.appendChild(a);
    a.click();
    a.remove();
  }
}
async function openVideoFolder(id) {
  try {
    const d = await api("/api/videos/" + id + "/open-folder", { method: "POST" });
    if (!d.ok) toast(d.message || "打开文件夹失败", true);
  } catch (e) {
    toast("打开文件夹失败：" + (e.message || e), true);
  }
}
function renderVideoResult(v) {
  const box = $("genVideoBox");
  if (v.status === "failed") {
    box.innerHTML = `<div class="gen-video-fail">生成失败：${esc(v.error || "未知错误")}<br>请检查 API Key / 模型 / 网络后重试。</div>`;
    return;
  }
  if (v.status === "demo") {
    box.innerHTML = `
      <div class="video-demo">
        <img src="/${esc(v.avatar_image)}" alt="">
        <div class="play" data-audio="${esc(v.audio_local)}"><svg><use href="#i-play"/></svg></div>
        <span class="tag">模拟视频 · 点击播放演示音频（未调用真实 API）</span>
      </div>
      <audio src="/${esc(v.audio_local)}"></audio>
      <div class="download-row"><button class="btn secondary" data-demo-play>播放 / 暂停</button></div>`;
    box.querySelector(".play").addEventListener("click", toggleDemoAudio);
    box.querySelector("[data-demo-play]").addEventListener("click", toggleDemoAudio);
    return;
  }
  box.innerHTML = `
    <video src="/${esc(v.video_local)}" controls autoplay muted playsinline></video>
    ${v.saved_path ? `<div class="saved-note">已保存到：${esc(v.saved_path)}</div>` : ""}
    <div class="download-row">
      <button class="btn primary" data-save="${esc(v.video_local)}"><svg><use href="#i-download"/></svg>保存视频</button>
      <button class="btn secondary" data-save="${esc(v.audio_local)}"><svg><use href="#i-download"/></svg>保存音频</button>
    </div>`;
  box.querySelectorAll("[data-save]").forEach((b) => b.addEventListener("click", () => saveLocal(b.dataset.save)));
}
function toggleDemoAudio(e) {
  const box = $("genVideoBox");
  const audio = box.querySelector("audio");
  const demo = box.querySelector(".video-demo");
  if (!audio) return;
  if (audio.paused) audio.play(); else audio.pause();
  if (demo) demo.classList.toggle("playing");
}

/* ---------------- 视频库（文件夹视图） ---------------- */
async function loadVideos(path) {
  if (typeof path === "string") S.libRel = path;
  try {
    const d = await api("/api/library/list?path=" + encodeURIComponent(S.libRel || ""));
    S.libRoot = d.root || "";
    S.libRel = d.path || "";
    S.libFolders = d.folders || [];
    S.libVideos = d.videos || [];
    S.videos = S.libVideos;
    renderLibPath(d);
    renderLibFolders();
    renderVideos();
  } catch (e) {
    if (S.libRel) { S.libRel = ""; return loadVideos(""); }
  }
}

function renderLibPath(d) {
  if (!d) return;
  const p = $("libRootPath");
  if (p) { p.textContent = d.root || ""; p.title = d.root || ""; }
  const hint = $("libRootHint");
  if (hint) hint.textContent = d.root ? (d.is_default ? "默认位置" : "自定义位置") : "";
  const crumbs = $("libBreadcrumb");
  if (!crumbs) return;
  crumbs.innerHTML = (d.breadcrumbs || []).map((c, i) => {
    const sep = i ? `<span class="lib-crumb-sep">/</span>` : "";
    const last = i === (d.breadcrumbs || []).length - 1;
    const label = i === 0 ? "视频库" : c.name;
    return `${sep}<button type="button" class="lib-crumb${last ? " current" : ""}" data-rel="${esc(c.rel)}" ${last ? "disabled" : ""}>${esc(label)}</button>`;
  }).join("");
  crumbs.querySelectorAll(".lib-crumb:not(.current)").forEach(b => b.addEventListener("click", () => loadVideos(b.dataset.rel)));
}

function renderLibFolders() {
  const grid = $("libFolderGrid");
  if (!grid) return;
  const folders = S.libFolders || [];
  grid.classList.toggle("hidden", !folders.length);
  grid.innerHTML = folders.map(f => `<button type="button" class="lib-folder-card" data-rel="${esc(f.rel)}">
    <span class="lib-folder-icon"><svg><use href="#i-folder"/></svg></span>
    <span class="lib-folder-meta"><b>${esc(f.name)}</b><small>${f.video_count || 0} 个视频</small></span>
    <span class="lib-folder-arrow">›</span>
  </button>`).join("");
  grid.querySelectorAll(".lib-folder-card").forEach(b => b.addEventListener("click", () => loadVideos(b.dataset.rel)));
}

function renderVideos() {
  const grid = $("videoGrid");
  if (!grid) return;
  const list = S.libVideos || [];
  if (!list.length) {
    const hasFolders = (S.libFolders || []).length > 0;
    grid.innerHTML = `<div class="empty-state" style="grid-column:1/-1">
      <svg><use href="#i-library"/></svg>
      <h3>${hasFolders ? "当前文件夹没有直接视频" : "这个文件夹还没有视频"}</h3>
      <p>${hasFolders ? "点上方子文件夹进入查看；只有直接放在当前文件夹的视频才会显示在这里。" : "到「批量混剪」第 4 步生成成片，或把视频放进这个文件夹。"}</p></div>`;
    renderLibBar();
    return;
  }
  grid.innerHTML = list.map(v => {
    const key = v.abs_path || v.path;
    const picked = S.libSel.has(key);
    const badge = `<span class="badge done">已完成</span>`;
    const meta = [v.size_mb ? `${v.size_mb} MB` : "", v.duration ? `时长 ${fmtDuration(v.duration)}` : "", v.mtime || ""].filter(Boolean).join(" · ");
    return `<div class="video-card${picked ? " sel" : ""}" data-path="${esc(key)}">
      <button class="pv-check${picked ? " on" : ""}" type="button" data-pick="${esc(key)}" title="${picked ? "取消选择" : "选择"}">${picked ? "✓" : ""}</button>
      <div class="thumb-wrap" data-play="${esc(key)}">
        <img src="${esc(v.thumb_url)}" alt="" loading="lazy" onerror="this.style.display='none';this.parentElement.classList.add('thumb-missing')">
        <div class="thumb-play" title="点击播放"><svg><use href="#i-play"/></svg></div>
      </div>
      <div class="vmeta">
        <div class="vnm">${esc(v.name || v.file_name || "视频")} ${badge}</div>
        <div class="vsub">${esc(meta)}</div>
        <div class="vops">
          <a class="btn small secondary" href="${esc(v.url)}" download="${esc(v.file_name || "")}"><svg><use href="#i-download"/></svg>保存</a>
          <button class="btn small ghost" data-open-lib="${esc(key)}" title="打开视频所在文件夹并定位到该视频"><svg><use href="#i-folder"/></svg>文件夹</button>
          <button class="btn small ghost" data-del-lib="${esc(key)}"><svg><use href="#i-trash"/></svg>删除</button>
        </div>
      </div>
    </div>`;
  }).join("");
  grid.querySelectorAll("[data-pick]").forEach(b => b.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const path = b.dataset.pick;
    if (S.libSel.has(path)) S.libSel.delete(path); else S.libSel.add(path);
    renderVideos();
  }));
  grid.querySelectorAll("[data-play]").forEach(w => w.addEventListener("click", () => {
    const path = w.dataset.play;
    const v = (S.libVideos || []).find(x => (x.abs_path || x.path) === path);
    if (!v) return;
    w.innerHTML = `<video class="inline-player" src="${esc(v.url)}" controls autoplay playsinline></video>`;
  }));
  grid.querySelectorAll("[data-open-lib]").forEach(b => b.addEventListener("click", () => openLibraryFolder(b.dataset.openLib)));
  grid.querySelectorAll("[data-del-lib]").forEach(b => b.addEventListener("click", () => askDeleteLibrary(b.dataset.delLib)));
  renderLibBar();
}

function renderLibBar() {
  const bar = $("libSelBar");
  if (!bar) return;
  const n = S.libSel.size;
  bar.classList.toggle("hidden", n === 0);
  const info = $("libSelInfo");
  if (info) info.textContent = `已选 ${n} 个`;
}

function libDeleteSelected() {
  const paths = [...S.libSel];
  if (!paths.length) return;
  $("confirmTitle").textContent = "删除视频";
  $("confirmMsg").textContent = `确定删除选中的 ${paths.length} 个视频吗？本地文件会一并移入回收站。`;
  S.confirmCb = async () => {
    try {
      const d = await api("/api/library/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths }),
      });
      toast(`已删除 ${d.count || paths.length} 个视频（文件已移入回收站）`);
      S.libSel.clear();
      await loadVideos();
    } catch (e) {}
  };
  openModal("modalConfirm");
}

async function askDeleteLibrary(path) {
  const v = (S.libVideos || []).find(x => (x.abs_path || x.path) === path);
  $("confirmTitle").textContent = "删除视频";
  $("confirmMsg").textContent = `确定删除「${v ? (v.name || v.file_name) : path}」吗？本地文件会一并移入回收站。`;
  S.confirmCb = async () => {
    try {
      await api("/api/library/delete", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ paths: [path] }),
      });
      toast("已删除");
      S.libSel.delete(path);
      await loadVideos();
    } catch (e) {}
  };
  openModal("modalConfirm");
}

async function openLibraryFolder(path) {
  try {
    await api("/api/library/open-folder", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
  } catch (e) {
    toast("打开文件夹失败：" + (e.message || e), true);
  }
}

async function createLibraryFolder() {
  const raw = window.prompt("新建文件夹名称", "");
  if (raw === null) return;
  const name = String(raw).trim();
  if (!name) return;
  try {
    const d = await api("/api/library/mkdir", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: S.libRel || "", name }),
    });
    toast("已新建文件夹：" + (d.name || name));
    S.libSel.clear();
    await loadVideos(S.libRel || "");
  } catch (e) {
    toast(e.message || "新建文件夹失败", true);
  }
}

async function pickFolder(defaultPath) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.choose_dir) {
    return await window.pywebview.api.choose_dir();
  }
  const v = window.prompt("请输入文件夹完整路径", defaultPath || "");
  return v ? v.trim() : "";
}

async function changeLibraryRoot() {
  const dir = await pickFolder(S.libRoot || "");
  if (!dir) return;
  if (!confirm("更换视频库位置后，旧视频不会自动迁移，仍留在原文件夹。确定更换吗？")) return;
  try {
    const d = await api("/api/library/set-root", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: dir }),
    });
    S.libRoot = d.root || dir;
    S.libRel = "";
    S.libSel.clear();
    toast("视频库位置已更换");
    await loadVideos("");
    syncMixSaveDefault();
  } catch (e) {}
}

function libPublishSelected() {
  const paths = [...S.libSel];
  if (!paths.length) return;
  PUB.selVideos = new Set(paths);
  PUB.localFiles = [];
  for (const v of S.libVideos || []) {
    const key = v.abs_path || v.path;
    if (PUB.selVideos.has(key)) PUB.videoNames[key] = v.name || v.file_name || "";
  }
  switchTab("publish");
  if (typeof pubLoadVideos === "function") pubLoadVideos();
}

function askDeleteVideo(id) {
  const v = (S.libVideos || []).find(x => x.path === id || x.id === id);
  askDeleteLibrary(v ? v.path : id);
}

function fmtDuration(sec) {
  const n = Math.max(0, Math.round(Number(sec) || 0));
  if (!n) return "";
  if (n < 60) return `${n}秒`;
  const m = Math.floor(n / 60), s = n % 60;
  return s ? `${m}分${s}秒` : `${m}分`;
}

function badgeFor(v) {
  const map = {
    done: `<span class="badge done">已完成</span>`,
    demo: `<span class="badge demo">模拟</span>`,
    failed: `<span class="badge failed">失败</span>`,
    queued: `<span class="badge queued">排队中</span>`,
    tts: `<span class="badge running">音频准备</span>`,
    video_submitted: `<span class="badge running">提交中</span>`,
    video_running: `<span class="badge running">生成中</span>`,
  };
  return map[v.status] || `<span class="badge queued">${esc(v.status)}</span>`;
}
function askDeleteVideo(id) {
  $("confirmTitle").textContent = "删除视频";
  $("confirmMsg").textContent = "确定删除这条视频吗？本地文件将一并移除。";
  S.confirmCb = async () => {
    try { await api(`/api/videos/${id}`, { method: "DELETE" }); toast("已删除"); await loadVideos(); } catch (e) {}
  };
  openModal("modalConfirm");
}

/* ---------------- 设置 ---------------- */
function fillSettings() {
  const c = S.cfg;
  if (!c) return;
  $("setWorkspace").value = c.workspace_id || "";
  $("setRegion").value = c.region || "cn-beijing";
  $("setWsDomain").checked = !!c.use_workspace_domain;
  $("setTtsModel").value = c.tts_model || "cosyvoice-v3-flash";
  $("setTtsRate").value = Number(c.tts_rate || 1);
  $("setRateVal").textContent = Number(c.tts_rate || 1).toFixed(1);
  $("setVideoModel").value = c.video_model || "wan2.5-i2v-preview";
  $("setProvider").value = c.video_provider || "aliyun";
  $("setKlingKey").value = c.kling_api_key || "";
  $("setKlingSecret").value = c.kling_api_secret || "";
  $("setKlingModel").value = c.kling_model || "kling-v1-avatar";
  $("setKlingBase").value = c.kling_base_url || "https://api.klingai.com";
  applyProviderUI(c.video_provider || "aliyun");
  $("setRes").value = c.video_resolution || "720P";
  $("setWatermark").checked = !!c.watermark;
  $("setVideoPrompt").value = c.video_prompt || "";
  $("setImageModel").value = c.image_model || "wan2.5-t2i-preview";
  $("setImageSize").value = c.image_size || "1024*1024";
  $("setPort").value = c.port || 8787;
  if ($("setSaveDir")) $("setSaveDir").value = c.video_save_dir || "";
  $("setDemoMode").checked = !!c.demo_mode;
  if ($("setAsrMode")) $("setAsrMode").value = c.asr_mode || "auto";
  if ($("setUpdateUrl")) $("setUpdateUrl").value = c.update_url || "";
  if ($("setUpdateAuto")) $("setUpdateAuto").checked = c.update_auto !== false;
  if (c.has_key) $("setKey").placeholder = "已配置：" + c.key_masked + "（留空保持不变）";
  else $("setKey").placeholder = "sk-…";
}
async function browseDir() {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.choose_dir) {
    const dir = await window.pywebview.api.choose_dir();
    if (dir) $("setSaveDir").value = dir;
    else toast("已取消选择");
    return;
  }
  // 浏览器模式降级：webkitdirectory 选择文件夹
  const inp = document.createElement("input");
  inp.type = "file";
  inp.setAttribute("webkitdirectory", "");
  inp.setAttribute("directory", "");
  inp.onchange = () => {
    const f = inp.files && inp.files[0];
    if (f && f.webkitRelativePath) {
      const dir = f.webkitRelativePath.split("/")[0];
      const path = "请手动填写该文件夹的完整路径：" + dir;
      toast(path);
    } else toast("请手动在输入框中填写目标文件夹的完整路径");
  };
  inp.click();
}
function applyProviderUI(p) {
  const help = { aliyun: "阿里万相：使用上方阿里云 API Key 即可生成，无需额外配置。", kling: "可灵 Avatar：图片+音频对口型，口型自然度与表情表现业界领先（评测第一梯队）。" };
  $("providerHelp").textContent = help[p] || "";
  $("klingFields").style.display = p === "kling" ? "" : "none";
}
async function saveConfig() {
  const patch = {
    workspace_id: $("setWorkspace").value.trim(),
    region: $("setRegion").value,
    use_workspace_domain: $("setWsDomain").checked,
    tts_model: $("setTtsModel").value,
    tts_voice: $("setTtsVoice").value,
    tts_rate: Number($("setTtsRate").value),
    video_model: $("setVideoModel").value,
    video_provider: $("setProvider").value,
    kling_api_key: $("setKlingKey").value.trim(),
    kling_api_secret: $("setKlingSecret").value.trim(),
    kling_model: $("setKlingModel").value.trim() || "kling-v1-avatar",
    kling_base_url: $("setKlingBase").value.trim() || "https://api.klingai.com",
    video_resolution: $("setRes").value,
    video_duration: Number($("setDuration").value),
    prompt_extend: true,
    watermark: $("setWatermark").checked,
    video_prompt: $("setVideoPrompt").value.trim(),
    image_model: $("setImageModel").value,
    image_size: $("setImageSize").value,
    port: Number($("setPort").value) || 8787,
    video_save_dir: $("setSaveDir") ? $("setSaveDir").value.trim() : (S.cfg ? (S.cfg.video_save_dir || "") : ""),
    demo_mode: $("setDemoMode").checked,
    asr_mode: $("setAsrMode") ? $("setAsrMode").value : "auto",
    update_url: $("setUpdateUrl") ? $("setUpdateUrl").value.trim() : "",
    update_auto: $("setUpdateAuto") ? $("setUpdateAuto").checked : true,
  };
  const key = $("setKey").value.trim();
  if (key) patch.api_key = key;
  try {
    await api("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
    toast("配置已保存");
    $("setKey").value = "";
    const st = await api("/api/state");
    S.cfg = st.config;
    S.durationOptions = st.duration_options || [5, 10];
    fillSettings(); fillDurationSelect(); applyStatePills();
  } catch (e) { /* toast */ }
}
async function testConfig() {
  const note = $("testNote");
  note.textContent = "测试中…";
  try {
    const d = await api("/api/config/test", { method: "POST" });
    note.textContent = d.message || "连接成功";
    toast(d.message || "连接成功");
  } catch (e) {
    note.textContent = e.message || "连接失败";
  }
}

/* ---------------- 管理员模式（仅管理方本机） ---------------- */
function refreshAdminUI() {
  const on = !!(S.cfg && S.cfg.admin_mode);
  if (document.body) document.body.classList.toggle("admin", on);
  if ($("navAdmin")) $("navAdmin").style.display = on ? "" : "none";
  if ($("navOrders")) $("navOrders").style.display = on ? "" : "none";
  if ($("navDashboard")) $("navDashboard").style.display = on ? "" : "none";
  if ($("navFeedback")) $("navFeedback").style.display = on ? "" : "none";
  if ($("btnAdminLogin")) $("btnAdminLogin").style.display = on ? "none" : "";
  if ($("btnAdminLogout")) $("btnAdminLogout").style.display = on ? "" : "none";
  if (!on && (S.tab === "admin" || S.tab === "orders" || S.tab === "feedback" || S.tab === "dashboard")) switchTab("settings");
}
async function adminLogin() {
  const pwd = (($("adminPwdInput") && $("adminPwdInput").value) || "").trim();
  if (!pwd) { toast("请输入管理员口令", true); return; }
  try {
    await api("/api/admin/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pwd }),
    });
    const st = await api("/api/state");
    S.cfg = st.config;
    $("modalAdminPwd").classList.add("hidden");
    refreshAdminUI();
    switchTab("admin");
    toast("已进入管理员设置");
  } catch (e) {}
}
async function adminLogout() {
  try {
    await api("/api/admin/logout", { method: "POST" });
    const st = await api("/api/state");
    S.cfg = st.config;
    refreshAdminUI();
    switchTab("settings");
    toast("已退出管理员模式");
  } catch (e) {}
}
async function saveSaveDir() {
  const v = $("setSaveDir").value.trim();
  try {
    await api("/api/config", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ video_save_dir: v }),
    });
    if (S.cfg) S.cfg.video_save_dir = v;
    if ($("saveDirNote")) $("saveDirNote").textContent = "已保存";
    toast("保存位置已保存");
  } catch (e) {}
}
async function exportFactory() {
  try {
    const d = await api("/api/admin/export-factory", { method: "POST" });
    if ($("factoryNote")) $("factoryNote").textContent = "已导出：" + (d.path || "");
    toast("出厂配置已导出");
  } catch (e) {}
}
function bindAdminUI() {
  // 隐藏入口：连续点击侧边栏「设置」图标 5 次唤起管理员登录（用户端不显示任何管理控件）
  const setNav = document.querySelector(".nav-item[data-tab='settings']");
  if (setNav) {
    let taps = 0, last = 0;
    setNav.addEventListener("click", () => {
      const now = Date.now();
      if (now - last > 1600) taps = 0;
      last = now;
      taps++;
      if (taps < 5) return;
      taps = 0;
      if (S.cfg && S.cfg.admin_mode) { switchTab("admin"); return; }
      const m = $("modalAdminPwd");
      if (!m) return;
      m.classList.remove("hidden");
      const i = $("adminPwdInput");
      if (i) { i.value = ""; setTimeout(() => i.focus(), 60); }
    });
  }
  if ($("btnAdminPwdOk")) $("btnAdminPwdOk").addEventListener("click", adminLogin);
  if ($("adminPwdInput")) $("adminPwdInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") adminLogin();
  });
  if ($("btnAdminLogout")) $("btnAdminLogout").addEventListener("click", adminLogout);
  if ($("btnSaveSaveDir")) $("btnSaveSaveDir").addEventListener("click", saveSaveDir);
  if ($("btnExportFactory")) $("btnExportFactory").addEventListener("click", exportFactory);
}

/* ---------------- 混剪 ---------------- */
const MIX = {
  mode: "audio", audioRel: "", audioName: "", audioSec: 0, audioApprox: false,
  ratio: "9:16", seg: "lazy",  headType: "fixed", headDir: "", headFile: "", headSeconds: 0,
  // 懒人：只剩「素材文件夹」一条来源；多段拼接常开；每段默认 3 秒，可自定义 1~30 秒
  tailDir: "", tailSource: "folder", tailFile: "", tailMulti: true, tailMirror: false, tailZoom: false,
  segMin: 3, segMax: 3, segCount: "",
  muteOriginal: true,
  pro: Array.from({ length: 20 }, () => ({ source: "folder", dir: "", file: "", sec: 5, mirror: false, keepOriginal: false })),
  proCount: 3, proUndo: null,
  proTailMirror: false, proTailZoom: false,
  useCover: true, coverMode: "generate", coverUploadPic: "", coverTemplate: "", coverStyle: "", coverUpload: "", coverTitle: "", coverSubtitle: "", coverSubtitle2: "", coverStickers: [], coverTextOpts: null, coverActiveRole: "title", subtitle: true, coverCat: "懒人封面", coverTitleOverlay: "", coverRatio: "9:16", coverTab: "template",
  coverSrcMode: "video", coverVideo: "", coverFrameT: 0, coverVideoDur: 0, coverCandidates: [], coverFrames: [], coverRandom: false, coverTextOpts: null, coverBaseFrame: false,
  subtitleIndustry: "general",
  covers: [], layeredCovers: [], coverBgList: [], coverBg: "", coverBgCat: "all", coverBgOpts: { zoom: 1, x: 0, y: 0, brightness: 1 }, coverLayers: [], coverLayerSelId: "", coverLayerTpl: "", coverLayered: false,
  polling: false, mixTasks: [],
  mixTasksKey: "mixTasksV1",
  saveDir: "", saveDirCustom: false, libRoot: "",
  // 背景音乐：默认开启 + 智能匹配；自定义模式走 bgmFile
  bgmOn: true, bgmMode: "auto", bgmFile: "", bgmVolume: 20, bgmList: [],
  bgmIndustry: "餐饮", bgmStyle: "", bgmLock: false, bgmPicked: "", bgmPickedName: "",
  // 现场录制
  recState: "idle", recMediaRecorder: null, recChunks: [], recStream: null, recTimer: null, recSeconds: 0, recBlob: null,
  // 字幕样式：字体/字号/颜色/位置/边距
  subStyle: { font: "msyh", size: "medium", color: "#ffffff", pos: "bottom", margin: 50 },
  // 我的常用封面（保存过的自定义模板）
  customCovers: [], customCat: "all",
  // 爆款链接改写
  srcMode: "self", linkUrl: "", linkPlatform: "", originText: "", rewriteText: "",
};
window.MIX = MIX;

function mixNormPath(v) {
  return String(v || "").replace(/\//g, "\\").replace(/\\+/g, "\\").replace(/\\$/, "").toLowerCase();
}

const MIX_SAVE_PREF_KEY = "mixSaveDirV1";

function mixLoadSavePref() {
  try {
    const raw = JSON.parse(localStorage.getItem(MIX_SAVE_PREF_KEY) || "null");
    if (raw && raw.dir) {
      MIX.saveDir = String(raw.dir);
      MIX.saveDirCustom = !!raw.custom;
    }
  } catch (e) {}
}

function mixPersistSavePref() {
  try {
    localStorage.setItem(MIX_SAVE_PREF_KEY, JSON.stringify({ dir: MIX.saveDir || "", custom: !!MIX.saveDirCustom }));
  } catch (e) {}
}

async function syncMixSaveDefault() {
  try {
    const d = await api("/api/library/config");
    MIX.libRoot = d.root || "";
    if (!MIX.saveDirCustom || !MIX.saveDir) {
      MIX.saveDir = MIX.libRoot;
      if ($("mixSaveDir")) $("mixSaveDir").value = MIX.saveDir;
    }
    if (MIX.saveDir) await mixSetSaveDir(MIX.saveDir);
    else updateMixSaveHint();
  } catch (e) {}
}

async function mixSetSaveDir(dir) {
  const v = (dir || "").trim();
  if (!v) { mixResetSaveDir(); return; }
  try {
    const info = await api("/api/library/path-info?path=" + encodeURIComponent(v));
    MIX.saveDir = info.abs || v;
    MIX.saveDirCustom = mixNormPath(MIX.saveDir) !== mixNormPath(MIX.libRoot);
    if ($("mixSaveDir")) $("mixSaveDir").value = MIX.saveDir;
    mixPersistSavePref();
    updateMixSaveHint(info);
  } catch (e) {
    toast(e.message || "路径不合法", true);
  }
}

function updateMixSaveHint(info) {
  const hint = $("mixSaveHint");
  if (!hint) return;
  hint.className = "help hidden";
  hint.textContent = "";
  if (!MIX.saveDir || !info) return;
  if (!info.exists || !info.is_dir) {
    hint.textContent = "文件夹不存在，请重新选择。";
    hint.className = "help bad";
    return;
  }
  if (!info.inside) {
    hint.textContent = "本次视频只保存到该文件夹，不会进入视频库。";
    hint.className = "help bad";
  }
}

async function mixBrowseSaveDir() {
  const dir = await pickFolder(MIX.saveDir || MIX.libRoot);
  if (!dir) return;
  await mixSetSaveDir(dir);
}

function mixResetSaveDir() {
  MIX.saveDirCustom = false;
  MIX.saveDir = MIX.libRoot || "";
  if ($("mixSaveDir")) $("mixSaveDir").value = MIX.saveDir;
  mixPersistSavePref();
  updateMixSaveHint({ exists: true, is_dir: true, inside: true });
}


// 贴纸库（前端点选，后端代码渲染）
// 贴纸库：全品类 200+（表情/手势/动物/食物/物品/符号/自然），可直接添加并自由拖动缩放
const MIX_STICKERS = [
  // 表情
  "😂","😭","😅","😆","😜","🤪","😝","😋","🤗","🫶","😍","🥰","😘","😎","🤩","🥳","😡","😤","😱","😴",
  "🤔","😏","🙄","😬","🤯","🥺","😢","😊","🙂","😌","🥶","🤑","😷","🤒","🤕","🤢","🤮","🤧","🥵","🥴",
  "😵","🤠","🥸","😈","👿","🤡","💀","👻","👽","🤖","😺","😸","😹","😻","😼","🙀","😿","😾",
  // 手势
  "👍","👎","👏","🙏","🤝","💪","✌️","👌","🤙","🫰","👋","🤚","✋","🖖","🤞","🤟","🤘","👈","👉","👆",
  "👇","☝️","✊","👊","🤛","🤜","👐","🤲","🙌",
  // 动物
  "🐶","🐱","🐭","🐹","🐰","🦊","🐻","🐼","🐨","🐯","🦁","🐮","🐷","🐸","🐵","🙈","🙉","🙊","🐒","🐔",
  "🐧","🐦","🐤","🦆","🦅","🦉","🦇","🐺","🐗","🐴","🦄","🐝","🐛","🦋","🐌","🐞","🐜","🦟","🦗","🐢",
  "🐍","🦎","🦖","🦕","🐙","🦑","🦐","🦞","🦀","🐡","🐠","🐟","🐬","🐳","🐋","🦈","🐊","🦓","🦍","🐘",
  "🦏","🐪","🐫","🦒","🦘","🐃","🐂","🐄","🐎","🦜","🦚","🦩","🦢","🦃","🐕","🐩",
  // 食物
  "🍏","🍎","🍐","🍊","🍋","🍌","🍉","🍇","🍓","🫐","🍈","🍒","🍑","🥭","🍍","🥥","🥝","🍅","🥑","🥦",
  "🥬","🥒","🌶","🌽","🥕","🥔","🍠","🥐","🥯","🍞","🥖","🧀","🥚","🍳","🧈","🥞","🥓","🥩","🍗","🍖",
  "🌭","🍔","🍟","🍕","🥪","🌮","🌯","🥗","🍝","🍜","🍲","🍛","🍣","🍱","🥟","🍤","🍙","🍚","🍡","🍧",
  "🍨","🍦","🥧","🧁","🍰","🎂","🍮","🍭","🍬","🍫","🍿","🍩","🍪","🌰","🥜","🍯","🥛","☕","🍵","🧃",
  "🥤","🍶","🍺","🍻","🥂","🍷","🍸","🍹","🍾","🥄","🍴",
  // 物品
  "👑","💎","💍","💄","👓","🕶","👔","👕","👖","👗","👘","🧢","👒","🎓","💼","🎒","🧳","🌂","🎁","🎈",
  "🎉","🎊","🎎","🎏","🎐","🧧","💻","🖥","⌨️","🖱","📱","📷","🎥","📺","📻","💿","📼","🔋","🔌","💡",
  "🔦","🕯","🗑","🧼","🧽","🧹","🧺","🚽","🛁","🛀","🧴","🪥","🪒","🔧","🔨","⚒","🔩","⚙","🔗","⛓",
  "🧲","🔬","🔭","🩺","💊","💉","🧬","🗿","🗺","🧭","⏳","⌛","⏰","⏱",
  // 符号
  "❤️","🧡","💛","💚","💙","💜","🖤","🤍","🤎","💔","💕","💞","💓","💗","💖","💘","💝","💟","💯","✅",
  "❌","❎","❗","❓","❕","❔","‼️","⁉️","☮️","✝️","☪️","🕉","✡️","🔯","☯️","⛎","♈","♉","♊","♋",
  "♌","♍","♎","♏","♐","♑","♒","♓","🆔","Ⓜ️",
  // 自然
  "☀️","🌤","⛅","🌥","🌧","⛈","🌩","❄️","⛄","🌬","💨","🌪","🌫","🌈","☔","⚡","🔥","💥","✨","🌟",
  "⭐","🌠","🌄","🌅","🌆","🌇","🌃","🌉","🌌","🎇","🎆","🧨","🎑","♨️","💧","💦","🫧","🌊"
];
let _stickerSlot = 0;
const _stickerPos = [
  { x: 0.83, y: 0.10 }, { x: 0.83, y: 0.78 }, { x: 0.06, y: 0.78 }, { x: 0.72, y: 0.40 },
];

/* ================= 贴纸库（分类 + 名称，供「＋ 添加贴纸」弹窗使用） =================
   每条 {c: 字符, n: 名称}；名称只用于搜索与提示，渲染仍用字符。 */
const MIX_STICKER_LIB = [
  { key: "hot", label: "热门", items: [
    { c: "🔥", n: "火焰" }, { c: "💯", n: "满分" }, { c: "✨", n: "闪光" }, { c: "❤️", n: "爱心" },
    { c: "👍", n: "点赞" }, { c: "🎉", n: "庆祝" }, { c: "😂", n: "笑哭" }, { c: "👉", n: "指向" },
    { c: "⭐", n: "星星" }, { c: "❗", n: "注意" }, { c: "💰", n: "赚钱" }, { c: "🎯", n: "目标" },
    { c: "🚀", n: "火箭" }, { c: "👑", n: "皇冠" }, { c: "💎", n: "钻石" }, { c: "📌", n: "图钉" },
  ] },
  { key: "face", label: "表情", items: [
    { c: "😀", n: "开心" }, { c: "😃", n: "大笑" }, { c: "😄", n: "微笑" }, { c: "😁", n: "露齿" },
    { c: "😆", n: "眯眼笑" }, { c: "😅", n: "冷汗" }, { c: "😂", n: "笑哭" }, { c: "🤣", n: "笑翻" },
    { c: "😊", n: "害羞" }, { c: "😇", n: "天使" }, { c: "🙂", n: "轻笑" }, { c: "🙃", n: "倒脸" },
    { c: "😉", n: "眨眼" }, { c: "😍", n: "爱慕" }, { c: "🥰", n: "喜欢" }, { c: "😘", n: "飞吻" },
    { c: "😗", n: "亲吻" }, { c: "😙", n: "笑吻" }, { c: "😚", n: "闭眼吻" }, { c: "😋", n: "美味" },
    { c: "😛", n: "吐舌" }, { c: "😜", n: "捣蛋" }, { c: "🤪", n: "疯狂" }, { c: "😝", n: "眯眼吐舌" },
    { c: "🤑", n: "发财" }, { c: "🤗", n: "拥抱" }, { c: "🤭", n: "偷笑" }, { c: "🤫", n: "嘘" },
    { c: "🤔", n: "思考" }, { c: "🤐", n: "封嘴" }, { c: "🤨", n: "挑眉" }, { c: "😐", n: "无语" },
    { c: "😑", n: "面无表情" }, { c: "😶", n: "沉默" }, { c: "😏", n: "得意" }, { c: "😒", n: "不爽" },
    { c: "🙄", n: "翻白眼" }, { c: "😬", n: "尴尬" }, { c: "🤥", n: "说谎" }, { c: "😌", n: "安心" },
    { c: "😔", n: "失落" }, { c: "😪", n: "困" }, { c: "🤤", n: "流口水" }, { c: "😴", n: "睡觉" },
    { c: "😷", n: "口罩" }, { c: "🤒", n: "发烧" }, { c: "🤕", n: "受伤" }, { c: "🤢", n: "恶心" },
    { c: "🤮", n: "呕吐" }, { c: "🤧", n: "打喷嚏" }, { c: "🥵", n: "热" }, { c: "🥶", n: "冷" },
    { c: "🥴", n: "晕" }, { c: "😵", n: "恍惚" }, { c: "🤯", n: "爆炸头" }, { c: "🤠", n: "牛仔" },
    { c: "🥳", n: "派对" }, { c: "🥺", n: "委屈" }, { c: "😢", n: "哭" }, { c: "😭", n: "大哭" },
    { c: "😤", n: "生气" }, { c: "😠", n: "愤怒" }, { c: "😡", n: "怒火" }, { c: "🤬", n: "骂人" },
    { c: "😱", n: "惊恐" }, { c: "😨", n: "害怕" }, { c: "😰", n: "焦虑" }, { c: "😥", n: "冷汗哭" },
    { c: "😓", n: "汗" }, { c: "🤗", n: "抱抱" }, { c: "🫶", n: "比心手" }, { c: "🤡", n: "小丑" },
    { c: "💀", n: "骷髅" }, { c: "👻", n: "幽灵" }, { c: "👽", n: "外星人" }, { c: "🤖", n: "机器人" },
    { c: "😺", n: "笑猫" }, { c: "😸", n: "眯眼猫" }, { c: "😹", n: "笑哭猫" }, { c: "😻", n: "爱慕猫" },
  ] },
  { key: "gesture", label: "手势", items: [
    { c: "👍", n: "点赞" }, { c: "👎", n: "点踩" }, { c: "👏", n: "鼓掌" }, { c: "🙏", n: "祈祷" },
    { c: "🤝", n: "握手" }, { c: "💪", n: "肌肉" }, { c: "✌️", n: "胜利" }, { c: "👌", n: "OK" },
    { c: "🤙", n: "打电话" }, { c: "🫰", n: "比心" }, { c: "👋", n: "挥手" }, { c: "🤚", n: "举手" },
    { c: "✋", n: "停止" }, { c: "🖖", n: "星际" }, { c: "🤞", n: "交叉手指" }, { c: "🤟", n: "爱你" },
    { c: "🤘", n: "摇滚" }, { c: "👈", n: "指左" }, { c: "👉", n: "指右" }, { c: "👆", n: "指上" },
    { c: "👇", n: "指下" }, { c: "☝️", n: "指天" }, { c: "✊", n: "拳头" }, { c: "👊", n: "出拳" },
    { c: "🤛", n: "左拳" }, { c: "🤜", n: "右拳" }, { c: "👐", n: "张开手" }, { c: "🤲", n: "托举" },
    { c: "🙌", n: "举双手" }, { c: "🖐", n: "五指" }, { c: "✍️", n: "书写" }, { c: "💅", n: "美甲" },
  ] },
  { key: "animal", label: "动物", items: [
    { c: "🐶", n: "狗" }, { c: "🐱", n: "猫" }, { c: "🐭", n: "老鼠" }, { c: "🐹", n: "仓鼠" },
    { c: "🐰", n: "兔子" }, { c: "🦊", n: "狐狸" }, { c: "🐻", n: "熊" }, { c: "🐼", n: "熊猫" },
    { c: "🐨", n: "考拉" }, { c: "🐯", n: "老虎" }, { c: "🦁", n: "狮子" }, { c: "🐮", n: "牛" },
    { c: "🐷", n: "猪" }, { c: "🐸", n: "青蛙" }, { c: "🐵", n: "猴子" }, { c: "🙈", n: "不敢看" },
    { c: "🐔", n: "鸡" }, { c: "🐧", n: "企鹅" }, { c: "🦆", n: "鸭子" }, { c: "🦅", n: "老鹰" },
    { c: "🦉", n: "猫头鹰" }, { c: "🐺", n: "狼" }, { c: "🐴", n: "马" }, { c: "🦄", n: "独角兽" },
    { c: "🐝", n: "蜜蜂" }, { c: "🦋", n: "蝴蝶" }, { c: "🐌", n: "蜗牛" }, { c: "🐢", n: "乌龟" },
    { c: "🐍", n: "蛇" }, { c: "🦖", n: "恐龙" }, { c: "🐙", n: "章鱼" }, { c: "🦀", n: "螃蟹" },
    { c: "🐟", n: "鱼" }, { c: "🐬", n: "海豚" }, { c: "🐳", n: "鲸鱼" }, { c: "🦈", n: "鲨鱼" },
    { c: "🐘", n: "大象" }, { c: "🦒", n: "长颈鹿" }, { c: "🦓", n: "斑马" }, { c: "🐫", n: "骆驼" },
  ] },
  { key: "food", label: "食物", items: [
    { c: "🍎", n: "苹果" }, { c: "🍐", n: "梨" }, { c: "🍊", n: "橘子" }, { c: "🍋", n: "柠檬" },
    { c: "🍌", n: "香蕉" }, { c: "🍉", n: "西瓜" }, { c: "🍇", n: "葡萄" }, { c: "🍓", n: "草莓" },
    { c: "🫐", n: "蓝莓" }, { c: "🍒", n: "樱桃" }, { c: "🍑", n: "桃子" }, { c: "🥭", n: "芒果" },
    { c: "🍍", n: "菠萝" }, { c: "🥥", n: "椰子" }, { c: "🥝", n: "猕猴桃" }, { c: "🍅", n: "番茄" },
    { c: "🥑", n: "牛油果" }, { c: "🥦", n: "西蓝花" }, { c: "🌽", n: "玉米" }, { c: "🥕", n: "胡萝卜" },
    { c: "🍞", n: "面包" }, { c: "🧀", n: "奶酪" }, { c: "🥚", n: "鸡蛋" }, { c: "🍳", n: "煎蛋" },
    { c: "🥞", n: "松饼" }, { c: "🥓", n: "培根" }, { c: "🍗", n: "鸡腿" }, { c: "🍔", n: "汉堡" },
    { c: "🍟", n: "薯条" }, { c: "🍕", n: "披萨" }, { c: "🌮", n: "墨西哥卷" }, { c: "🥗", n: "沙拉" },
    { c: "🍜", n: "面条" }, { c: "🍲", n: "火锅" }, { c: "🍣", n: "寿司" }, { c: "🍤", n: "虾" },
    { c: "🍰", n: "蛋糕" }, { c: "🍩", n: "甜甜圈" }, { c: "🍿", n: "爆米花" }, { c: "🍫", n: "巧克力" },
    { c: "☕", n: "咖啡" }, { c: "🍵", n: "茶" }, { c: "🥤", n: "饮料" }, { c: "🍺", n: "啤酒" },
    { c: "🍷", n: "红酒" }, { c: "🍾", n: "香槟" }, { c: "🍴", n: "餐具" }, { c: "🥢", n: "筷子" },
  ] },
  { key: "item", label: "物品", items: [
    { c: "👑", n: "皇冠" }, { c: "💎", n: "钻石" }, { c: "💍", n: "戒指" }, { c: "💄", n: "口红" },
    { c: "👓", n: "眼镜" }, { c: "🕶", n: "墨镜" }, { c: "👔", n: "领带" }, { c: "👗", n: "裙子" },
    { c: "🧢", n: "棒球帽" }, { c: "🎓", n: "毕业帽" }, { c: "💼", n: "公文包" }, { c: "🎒", n: "书包" },
    { c: "🧳", n: "行李箱" }, { c: "🌂", n: "雨伞" }, { c: "🎁", n: "礼物" }, { c: "🎈", n: "气球" },
    { c: "🎉", n: "彩带" }, { c: "🎊", n: "彩球" }, { c: "🧧", n: "红包" }, { c: "💻", n: "电脑" },
    { c: "🖥", n: "显示器" }, { c: "⌨️", n: "键盘" }, { c: "🖱", n: "鼠标" }, { c: "📱", n: "手机" },
    { c: "📷", n: "相机" }, { c: "🎥", n: "摄像机" }, { c: "📺", n: "电视" }, { c: "📻", n: "收音机" },
    { c: "💡", n: "灯泡" }, { c: "🔦", n: "手电" }, { c: "🕯", n: "蜡烛" }, { c: "🧲", n: "磁铁" },
    { c: "🔧", n: "扳手" }, { c: "🔨", n: "锤子" }, { c: "⚙", n: "齿轮" }, { c: "🔗", n: "链接" },
    { c: "🔬", n: "显微镜" }, { c: "🔭", n: "望远镜" }, { c: "🗿", n: "石像" }, { c: "🗺", n: "地图" },
    { c: "🧭", n: "指南针" }, { c: "⏳", n: "沙漏" }, { c: "⌛", n: "计时" }, { c: "⏰", n: "闹钟" },
    { c: "🔑", n: "钥匙" }, { c: "🗝", n: "旧钥匙" }, { c: "🔒", n: "锁" }, { c: "📎", n: "回形针" },
  ] },
  { key: "symbol", label: "符号", items: [
    { c: "❤️", n: "红心" }, { c: "🧡", n: "橙心" }, { c: "💛", n: "黄心" }, { c: "💚", n: "绿心" },
    { c: "💙", n: "蓝心" }, { c: "💜", n: "紫心" }, { c: "🖤", n: "黑心" }, { c: "🤍", n: "白心" },
    { c: "💔", n: "心碎" }, { c: "💕", n: "两心" }, { c: "💞", n: "旋转心" }, { c: "💓", n: "心跳" },
    { c: "💗", n: "成长心" }, { c: "💖", n: "闪亮心" }, { c: "💘", n: "箭穿心" }, { c: "💝", n: "礼物心" },
    { c: "💯", n: "满分" }, { c: "✅", n: "对勾" }, { c: "❌", n: "叉" }, { c: "❎", n: "否定" },
    { c: "❗", n: "感叹" }, { c: "❓", n: "问号" }, { c: "❕", n: "白感叹" }, { c: "❔", n: "白问号" },
    { c: "‼️", n: "双感叹" }, { c: "⁉️", n: "感叹问号" }, { c: "☮️", n: "和平" }, { c: "☯️", n: "太极" },
    { c: "♻️", n: "回收" }, { c: "⚠️", n: "警告" }, { c: "🚫", n: "禁止" }, { c: "⭕", n: "圆圈" },
    { c: "🔴", n: "红点" }, { c: "🟠", n: "橙点" }, { c: "🟡", n: "黄点" }, { c: "🟢", n: "绿点" },
    { c: "🔵", n: "蓝点" }, { c: "🟣", n: "紫点" }, { c: "⚫", n: "黑点" }, { c: "⚪", n: "白点" },
    { c: "🔺", n: "红三角" }, { c: "🔻", n: "倒三角" }, { c: "🔶", n: "橙菱形" }, { c: "🔷", n: "蓝菱形" },
  ] },
  { key: "arrow", label: "箭头", items: [
    { c: "➡️", n: "右箭头" }, { c: "⬅️", n: "左箭头" }, { c: "⬆️", n: "上箭头" }, { c: "⬇️", n: "下箭头" },
    { c: "↗️", n: "右上" }, { c: "↘️", n: "右下" }, { c: "↖️", n: "左上" }, { c: "↙️", n: "左下" },
    { c: "↔️", n: "左右" }, { c: "↕️", n: "上下" }, { c: "🔄", n: "循环" }, { c: "🔃", n: "顺时针" },
    { c: "🔁", n: "重复" }, { c: "🔂", n: "单曲" }, { c: "▶️", n: "播放" }, { c: "⏸", n: "暂停" },
    { c: "⏹", n: "停止" }, { c: "⏭", n: "下一首" }, { c: "⏮", n: "上一首" }, { c: "🔙", n: "返回" },
    { c: "🔚", n: "结束" }, { c: "🔛", n: "开启" }, { c: "🔝", n: "置顶" }, { c: "🆕", n: "新" },
    { c: "🆗", n: "OK" }, { c: "🆒", n: "酷" }, { c: "🆓", n: "免费" }, { c: "🔥", n: "火" },
  ] },
  { key: "nature", label: "自然天气", items: [
    { c: "☀️", n: "太阳" }, { c: "🌤", n: "晴间云" }, { c: "⛅", n: "多云" }, { c: "🌥", n: "阴" },
    { c: "🌧", n: "下雨" }, { c: "⛈", n: "雷雨" }, { c: "🌩", n: "闪电云" }, { c: "❄️", n: "雪花" },
    { c: "⛄", n: "雪人" }, { c: "🌬", n: "风" }, { c: "💨", n: "快风" }, { c: "🌪", n: "龙卷风" },
    { c: "🌫", n: "雾" }, { c: "🌈", n: "彩虹" }, { c: "☔", n: "雨伞雨" }, { c: "⚡", n: "闪电" },
    { c: "🔥", n: "火" }, { c: "💥", n: "爆炸" }, { c: "✨", n: "星光" }, { c: "🌟", n: "闪光星" },
    { c: "⭐", n: "星" }, { c: "🌠", n: "流星" }, { c: "🌄", n: "日出山" }, { c: "🌅", n: "日出" },
    { c: "🌆", n: "黄昏" }, { c: "🌇", n: "夕阳" }, { c: "🌃", n: "夜景" }, { c: "🌉", n: "夜桥" },
    { c: "🌌", n: "银河" }, { c: "🎇", n: "烟花" }, { c: "🎆", n: "烟火" }, { c: "🧨", n: "鞭炮" },
    { c: "💧", n: "水滴" }, { c: "💦", n: "水花" }, { c: "🫧", n: "泡泡" }, { c: "🌊", n: "海浪" },
  ] },
  { key: "shape", label: "标签形状", items: [
    { c: "🔖", n: "书签" }, { c: "🏷️", n: "标签" }, { c: "📌", n: "图钉" }, { c: "📍", n: "定位" },
    { c: "📢", n: "喇叭" }, { c: "📣", n: "扩音" }, { c: "💬", n: "对话" }, { c: "💭", n: "思考泡" },
    { c: "🗯️", n: "怒气泡" }, { c: "🔔", n: "铃铛" }, { c: "🔕", n: "静音" }, { c: "🎯", n: "靶心" },
    { c: "🎪", n: "马戏" }, { c: "🏁", n: "终点旗" }, { c: "🚩", n: "红旗" }, { c: "🏳️", n: "白旗" },
    { c: "🎗️", n: "丝带" }, { c: "🏵️", n: "花结" }, { c: "💠", n: "菱形饰" }, { c: "🔰", n: "新手" },
  ] },
  { key: "festival", label: "节日祝福", items: [
    { c: "🎄", n: "圣诞树" }, { c: "🎅", n: "圣诞老人" }, { c: "🎁", n: "礼物" }, { c: "🎃", n: "南瓜灯" },
    { c: "🧧", n: "红包" }, { c: "🏮", n: "灯笼" }, { c: "🎐", n: "风铃" }, { c: "🎋", n: "七夕树" },
    { c: "🥮", n: "月饼" }, { c: "🎑", n: "月夜" }, { c: "🐲", n: "龙" }, { c: "🧨", n: "鞭炮" },
    { c: "🎆", n: "烟花" }, { c: "🎇", n: "仙女棒" }, { c: "🎂", n: "生日蛋糕" }, { c: "🍾", n: "香槟" },
  ] },
  { key: "sport", label: "运动休闲", items: [
    { c: "⚽", n: "足球" }, { c: "🏀", n: "篮球" }, { c: "🏈", n: "橄榄球" }, { c: "⚾", n: "棒球" },
    { c: "🎾", n: "网球" }, { c: "🏐", n: "排球" }, { c: "🎱", n: "台球" }, { c: "🏓", n: "乒乓" },
    { c: "🏸", n: "羽毛球" }, { c: "🥊", n: "拳击" }, { c: "🏋️", n: "举重" }, { c: "🧘", n: "瑜伽" },
    { c: "🏃", n: "跑步" }, { c: "🚴", n: "骑行" }, { c: "🏊", n: "游泳" }, { c: "⛹️", n: "运球" },
    { c: "🎮", n: "游戏" }, { c: "🎲", n: "骰子" }, { c: "🃏", n: "扑克" }, { c: "🎳", n: "保龄球" },
  ] },
  { key: "music", label: "音乐娱乐", items: [
    { c: "🎵", n: "音符" }, { c: "🎶", n: "多音符" }, { c: "🎤", n: "麦克风" }, { c: "🎧", n: "耳机" },
    { c: "🎼", n: "乐谱" }, { c: "🎹", n: "钢琴" }, { c: "🥁", n: "鼓" }, { c: "🎸", n: "吉他" },
    { c: "🎺", n: "小号" }, { c: "🎻", n: "小提琴" }, { c: "🎬", n: "场记板" }, { c: "🎭", n: "戏剧" },
    { c: "🎨", n: "调色板" }, { c: "🎪", n: "马戏团" }, { c: "🎟️", n: "门票" }, { c: "🎫", n: "票" },
    { c: "📸", n: "拍照" }, { c: "📹", n: "录像" }, { c: "📺", n: "电视" }, { c: "🎙️", n: "录音" },
  ] },
  { key: "travel", label: "交通出行", items: [
    { c: "🚗", n: "汽车" }, { c: "🚕", n: "出租" }, { c: "🚙", n: "越野" }, { c: "🚌", n: "公交" },
    { c: "🚓", n: "警车" }, { c: "🚑", n: "救护车" }, { c: "🚒", n: "消防车" }, { c: "🏍", n: "摩托" },
    { c: "🚲", n: "自行车" }, { c: "🛵", n: "电动车" }, { c: "✈️", n: "飞机" }, { c: "🚀", n: "火箭" },
    { c: "🚂", n: "火车" }, { c: "🚄", n: "高铁" }, { c: "🚢", n: "轮船" }, { c: "⛵", n: "帆船" },
    { c: "🗺", n: "地图" }, { c: "🧭", n: "指南针" }, { c: "🏝", n: "海岛" }, { c: "🏔", n: "雪山" },
    { c: "🏕", n: "露营" }, { c: "🌍", n: "地球" }, { c: "🌏", n: "亚洲" }, { c: "🌎", n: "美洲" },
  ] },
  { key: "money", label: "钱币商务", items: [
    { c: "💰", n: "钱袋" }, { c: "💵", n: "美元" }, { c: "💴", n: "日元" }, { c: "💶", n: "欧元" },
    { c: "💷", n: "英镑" }, { c: "💳", n: "信用卡" }, { c: "💎", n: "钻石" }, { c: "🪙", n: "金币" },
    { c: "📈", n: "上涨" }, { c: "📉", n: "下跌" }, { c: "📊", n: "柱状图" }, { c: "🧾", n: "收据" },
    { c: "💼", n: "公文包" }, { c: "🏦", n: "银行" }, { c: "🏧", n: "ATM" }, { c: "🛒", n: "购物车" },
    { c: "🏷️", n: "折扣" }, { c: "🎯", n: "目标" }, { c: "🥇", n: "金牌" }, { c: "🏆", n: "奖杯" },
  ] },
  { key: "medical", label: "医疗健康", items: [
    { c: "🩺", n: "听诊器" }, { c: "💊", n: "药丸" }, { c: "💉", n: "注射" }, { c: "🧬", n: "DNA" },
    { c: "🦠", n: "病毒" }, { c: "🧪", n: "试管" }, { c: "🧫", n: "培养皿" }, { c: "🏥", n: "医院" },
    { c: "🚑", n: "救护车" }, { c: "😷", n: "口罩" }, { c: "🧼", n: "肥皂" }, { c: "🧴", n: "消毒液" },
    { c: "🫀", n: "心脏" }, { c: "🧠", n: "大脑" }, { c: "🫁", n: "肺" }, { c: "🦷", n: "牙齿" },
  ] },
];

let _stkCat = "hot";
let _stkQuery = "";

function stickerFlat() {
  if (!MIX_STICKER_LIB._flat) {
    MIX_STICKER_LIB._flat = MIX_STICKER_LIB.flatMap((cat) => cat.items.map((it) => ({ c: it.c, n: it.n, cat: cat.label })));
  }
  return MIX_STICKER_LIB._flat;
}

function stickerModalRender() {
  const cats = $("stickerCats");
  if (!cats) return;
  cats.innerHTML = MIX_STICKER_LIB.map((cat) =>
    `<button class="sticker-cat${cat.key === _stkCat ? " active" : ""}" data-cat="${cat.key}" type="button">${cat.label}</button>`).join("");
  const body = $("stickerBody");
  let items = _stkQuery
    ? stickerFlat().filter((it) => it.n.includes(_stkQuery) || it.c === _stkQuery)
    : (MIX_STICKER_LIB.find((c) => c.key === _stkCat) || MIX_STICKER_LIB[0]).items;
  if ($("stickerCount")) $("stickerCount").textContent = _stkQuery ? `搜索到 ${items.length} 个` : `共 ${items.length} 个`;
  if (!items.length) {
    body.innerHTML = `<div class="sticker-empty">没找到匹配的贴纸，换个词试试</div>`;
    return;
  }
  body.innerHTML = items.map((it) =>
    `<button class="sticker-item" data-char="${esc(it.c)}" title="${esc(it.n)}"><span>${it.c}</span><i>${esc(it.n)}</i></button>`).join("");
}

function stickerModalOpen() {
  const m = $("stickerModal");
  if (!m) return;
  m.classList.remove("hidden");
  stickerModalRender();
  stickerTipUpdate();
}
function stickerModalClose() { const m = $("stickerModal"); if (m) m.classList.add("hidden"); }
function stickerTipUpdate() {
  const t = $("stickerTip");
  if (!t) return;
  const n = MIX.coverLayered
    ? (MIX.coverLayers || []).filter((l) => l.type === "sticker" || l.type === "emoji").length
    : (MIX.coverStickers || []).length;
  t.textContent = `已添加 ${n} 个贴纸`;
}

function stickerAdd(ch) {
  if (!ch) return;
  const pos = _stickerPos[_stickerSlot % _stickerPos.length];
  _stickerSlot++;
  if (MIX.coverLayered) {
    // 分层模板：贴纸作为独立图层，可用右下角缩放、右上角旋转
    MIX.coverLayers = MIX.coverLayers || [];
    MIX.coverLayers.push({
      id: "l_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 5),
      type: "sticker", text: ch, x: pos.x, y: pos.y,
      size: 0.11, scale: 1, rot: 0, color: "#FFFFFF",
    });
    mixRenderLayeredCanvas();
    mixRenderLayerList();
    mixCoverRefresh();
    stickerTipUpdate();
    return;
  }
  MIX.coverStickers = MIX.coverStickers || [];
  MIX.coverStickers.push({ char: ch, x: pos.x, y: pos.y, size: 0.11, rot: 0, color: "#FFFFFF", shadow: 1 });
  mixCoverStickerOverlay();
  stickerTipUpdate();
}

function stickerInit() {
  const btn = $("mixAddSticker");
  if (btn) btn.addEventListener("click", stickerModalOpen);
  if ($("stickerClose")) $("stickerClose").addEventListener("click", stickerModalClose);
  if ($("stickerDone")) $("stickerDone").addEventListener("click", stickerModalClose);
  if ($("stickerModal")) $("stickerModal").addEventListener("click", (e) => { if (e.target.id === "stickerModal") stickerModalClose(); });
  if ($("stickerCats")) $("stickerCats").addEventListener("click", (e) => {
    const b = e.target.closest(".sticker-cat");
    if (!b) return;
    _stkCat = b.dataset.cat;
    _stkQuery = "";
    if ($("stickerSearch")) $("stickerSearch").value = "";
    stickerModalRender();
  });
  if ($("stickerBody")) $("stickerBody").addEventListener("click", (e) => {
    const b = e.target.closest(".sticker-item");
    if (!b) return;
    stickerAdd(b.dataset.char);
    b.classList.add("added");
    setTimeout(() => b.classList.remove("added"), 260);
  });
  if ($("stickerSearch")) {
    $("stickerSearch").addEventListener("input", (e) => { _stkQuery = (e.target.value || "").trim(); stickerModalRender(); });
  }
  if ($("stickerUndo")) $("stickerUndo").addEventListener("click", () => {
    if (MIX.coverLayered) {
      const list = (MIX.coverLayers || []).slice().reverse();
      const last = list.find((l) => l.type === "sticker" || l.type === "emoji");
      if (last) { mixDeleteLayerById(last.id); stickerTipUpdate(); }
      return;
    }
    if (!(MIX.coverStickers || []).length) return;
    MIX.coverStickers.pop();
    mixCoverStickerOverlay();
    stickerTipUpdate();
  });
}

function clampNum(v, lo, hi) { const n = Number(v); return Number.isFinite(n) ? Math.max(lo, Math.min(hi, n)) : lo; }

function fillMixVoiceSelect() {
  const sel = $("mixVoiceSelect");
  if (!sel) return;
  const custom = (S.customVoices || []).map((v) => `<option value="${esc(v.voice_id || v.id)}">${esc(v.name)}（我的音色）</option>`).join("");
  const sys = (S.voiceOptions || []).map((v) => `<option value="${esc(v.id)}">${esc(v.name)}</option>`).join("");
  sel.innerHTML = `<option value="">跟随默认音色（${esc(S.cfg ? S.cfg.tts_voice : "")}）</option>` +
    (custom ? `<optgroup label="我的音色">${custom}</optgroup>` : "") +
    (sys ? `<optgroup label="系统音色">${sys}</optgroup>` : "");
}

function mixLoadSubtitleIndustry() {
  const sel = $("mixSubtitleIndustry");
  if (!sel) return;
  const v = (S.cfg && S.cfg.subtitle_industry) || "general";
  const has = Array.from(sel.options).some((o) => o.value === v);
  sel.value = has ? v : "general";
  MIX.subtitleIndustry = sel.value;
}

function mixInit() {
  if ($("btnMixSaveBrowse")) $("btnMixSaveBrowse").addEventListener("click", mixBrowseSaveDir);
  if ($("btnMixSaveReset")) $("btnMixSaveReset").addEventListener("click", mixResetSaveDir);
  mixLoadSubtitleIndustry();
  mixLoadSavePref();
  syncMixSaveDefault();
  $("mixModeTts").addEventListener("click", () => setMixAudioMode("tts"));
  $("mixModeAudio").addEventListener("click", () => setMixAudioMode("audio"));
  if ($("mixModeRec")) $("mixModeRec").addEventListener("click", () => setMixAudioMode("rec"));
  const md = $("mixAudioDrop");
  md.addEventListener("click", () => $("mixAudioFile").click());
  md.addEventListener("dragover", (e) => { e.preventDefault(); md.classList.add("over"); });
  md.addEventListener("dragleave", () => md.classList.remove("over"));
  md.addEventListener("drop", (e) => {
    e.preventDefault(); md.classList.remove("over");
    if (e.dataTransfer.files.length) handleMixAudioFile(e.dataTransfer.files[0]);
  });
  $("mixAudioFile").addEventListener("change", (e) => e.target.files.length && handleMixAudioFile(e.target.files[0]));
  $("mixText").addEventListener("input", onMixTextInput);

  // 文案来源切换：自己写 / 爆款链接改写
  document.querySelectorAll("#mixSrcSwitch .seg-btn").forEach((b) => b.addEventListener("click", () => {
    setMixSrcMode(b.dataset.srcmode);
  }));
  $("mixLinkExtract").addEventListener("click", mixExtractLink);
  $("mixLinkInput").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); mixExtractLink(); } });
  $("mixRewriteBtn").addEventListener("click", () => mixRewriteText());

  document.querySelectorAll("#mixModeSeg .seg-btn[data-seg]").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#mixModeSeg .seg-btn[data-seg]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    MIX.seg = b.dataset.seg;
    $("mixLazy").classList.toggle("hidden", MIX.seg !== "lazy");
    $("mixPro").classList.toggle("hidden", MIX.seg !== "pro");
    mixDiffCheck();
  }));

  document.querySelectorAll("#mixRatioBar .ratio-btn[data-ratio]").forEach((c) => c.addEventListener("click", () => {
    document.querySelectorAll("#mixRatioBar .ratio-btn[data-ratio]").forEach((x) => x.classList.remove("active"));
    c.classList.add("active");
    MIX.ratio = c.dataset.ratio;
    // 封面编辑区完全联动成片比例：同步封面模板比例，已选模板比例不符则清空
    const oldRatio = MIX.coverRatio;
    MIX.coverRatio = c.dataset.ratio;
    if (oldRatio !== MIX.coverRatio && MIX.coverLayered) {
      MIX.coverLayered = false;
      MIX.coverLayers = [];
      MIX.coverLayerTpl = "";
      MIX.coverLayerSelId = "";
      MIX.coverBg = "";
      MIX.coverTextOpts = null;
      MIX.coverTitle = "";
      MIX.coverSubtitle = "";
      MIX.coverSubtitle2 = "";
      MIX.coverStyle = "";
      toast("已切换画幅，请重新选择对应比例的封面模板");
    }
    const cur = MIX.covers.find((cv) => cv.file === MIX.coverTemplate);
    if (cur && (cur.ratio || "16:9") !== MIX.coverRatio) {
      MIX.coverTemplate = "";
      MIX.coverStyle = "";
    }
    mixRenderCoverGrid();
    mixCoverRefresh();
    mixCoverTextOverlay();
    mixDiffCheck();
  }));

  // 懒人混剪：视频开头可选，不设时长（按素材原长），浏览后就地显示路径
  MIX.headSeconds = 0;
  const showHeadPath = () => {
    const box = $("lazyHeadShow");
    if (!box) return;
    if (MIX.headFile) { box.textContent = MIX.headFile; box.classList.remove("hidden"); }
    else { box.textContent = ""; box.classList.add("hidden"); }
  };

  document.querySelectorAll("#tab-mix [data-pick]").forEach((b) => b.addEventListener("click", async () => {
    const t = b.dataset.pick;
    if (t === "tailDir") { MIX.tailDir = await pickDir(); $("tailDirShow").textContent = MIX.tailDir || "未选择"; }
    else if (t === "headFile") { const f = await pickFile("视频文件 (*.mp4;*.mov;*.avi;*.mkv;*.wmv)", "所有文件 (*.*)"); if (f) { MIX.headFile = f; MIX.headType = "fixed"; showHeadPath(); ensureCoverBox(); activateCoverVideoPanel(); } }
    else if (t === "coverUpload") { const f = await pickFile("图片文件 (*.jpg;*.jpeg;*.png;*.webp)", "所有文件 (*.*)"); if (f) { MIX.coverUpload = f; MIX.coverSrcMode = "template"; MIX.coverBaseFrame = false; $("coverUploadShow").textContent = f; mixRenderCoverGrid(); mixCoverRefresh(); } }
    else if (t === "coverUploadPic") { const f = await pickFile("图片文件 (*.jpg;*.jpeg;*.png;*.webp)", "所有文件 (*.*)"); if (f) { MIX.coverUploadPic = f; $("coverUploadPicShow").textContent = f; mixCoverRefresh(); } }
    mixDiffCheck();
  }));
  showHeadPath();

  // 每段时长：单个拉条，1~60 秒，默认 3 秒
  const applySegRange = (raw) => {
    const v = Math.max(1, Math.min(60, Math.round(Number(raw) || 3)));
    MIX.segMin = v; MIX.segMax = v;
    if ($("lazySegRange")) $("lazySegRange").value = v;
    if ($("lazySegVal")) $("lazySegVal").textContent = v;
    mixDiffCheck();
  };
  if ($("lazySegRange")) $("lazySegRange").addEventListener("input", (e) => applySegRange(e.target.value));
  applySegRange(MIX.segMin || 3);

  $("lazyTailMirror").addEventListener("change", (e) => { MIX.tailMirror = e.target.checked; });
  $("lazyTailZoom").addEventListener("change", (e) => { MIX.tailZoom = e.target.checked; });
  if ($("mixMuteOriginal")) $("mixMuteOriginal").addEventListener("change", (e) => { MIX.muteOriginal = e.target.checked; });
  MIX.segCount = "";
  MIX.tailMulti = true;

  // 背景音乐：启用开关 + 智能 / 自定义（同一套 seg 选项卡）；智能模式只按行业抽
  const bgmTipMap = {
    "餐饮": "轻快吉他 + 轻打击，烟火气，适合探店与出餐快剪",
    "教培": "沉稳钢琴底，不抢人声，适合口播讲解",
    "带货": "强鼓点可卡点，跟卖点切镜头，节奏往前推",
    "情感": "慢速钢琴 + 氛围铺底，无鼓点，适合情绪与治愈（心理同此）",
    "科技": "电子推进感 + 沉稳底，适合数码评测与 AI 讲解",
    "美妆": "轻快明亮，适合上妆前后对比与种草",
    "母婴": "温柔钢琴 + 轻快，适合育儿日常与陪伴",
    "健身": "强节奏鼓点，适合训练动作与燃脂打卡",
    "家居": "松弛生活感，适合空间展示与改造前后",
    "旅拍": "轻快氛围，适合沿途风景与城市漫游",
    "汽车": "推进感与沉稳并存，适合车型讲解与试驾",
    "职场": "沉稳克制，适合经验分享与干货拆解",
    "医疗": "冷静沉稳，适合科普与就诊流程说明",
    "通用": "氛围铺底，什么内容都不违和",
  };
  const syncBgmMode = () => {
    const auto = MIX.bgmMode !== "custom";
    document.querySelectorAll("#mixBgmSeg .seg-btn[data-bgmmode]").forEach((c) => {
      c.classList.toggle("active", (c.dataset.bgmmode === "auto") === auto);
    });
    if ($("mixBgmAutoPanel")) $("mixBgmAutoPanel").classList.toggle("hidden", !auto);
    if ($("mixBgmCustomPanel")) $("mixBgmCustomPanel").classList.toggle("hidden", auto);
    syncBgmEnable();
  };
  const syncBgmEnable = () => {
    const on = !!MIX.bgmOn;
    if ($("mixBgmEnable")) $("mixBgmEnable").checked = on;
    const sec = $("mixBgmSection");
    if (sec) sec.classList.toggle("bgm-off", !on);
    if ($("mixBgmSel")) $("mixBgmSel").disabled = !on || !MIX.bgmList.length;
    if (!on) stopMixBgmPreview();
  };
  document.querySelectorAll("#mixBgmSeg .seg-btn[data-bgmmode]").forEach((c) => c.addEventListener("click", () => {
    MIX.bgmMode = c.dataset.bgmmode === "custom" ? "custom" : "auto";
    stopMixBgmPreview();
    syncBgmMode();
  }));
  if ($("mixBgmEnable")) $("mixBgmEnable").addEventListener("change", (e) => { MIX.bgmOn = e.target.checked; syncBgmEnable(); });
  const syncBgmTip = () => {
    const ind = MIX.bgmIndustry || "餐饮";
    if ($("bgmMoodTip")) $("bgmMoodTip").textContent = bgmTipMap[ind] || "";
  };
  if ($("bgmIndustry")) $("bgmIndustry").addEventListener("change", (e) => {
    MIX.bgmIndustry = e.target.value || "餐饮";
    syncBgmTip();
  });
  syncBgmMode();
  syncBgmTip();
  if ($("bgmIndustry")) $("bgmIndustry").value = MIX.bgmIndustry || "餐饮";

  // 现场录制（纯本地麦克风录音，转 WAV 后上传，不消耗任何云端额度）
  if ($("mixRecBtn")) $("mixRecBtn").addEventListener("click", () => mixRecToggle());
  if ($("mixRecReset")) $("mixRecReset").addEventListener("click", () => mixRecReset());

  buildProGroups();
  $("proCountMinus").addEventListener("click", () => proSetCount(MIX.proCount - 1));
  $("proCountPlus").addEventListener("click", () => proSetCount(MIX.proCount + 1));
  $("proGroupCount").addEventListener("change", (e) => proSetCount(e.target.value));
  $("proAvgFitBtn").addEventListener("click", proApplyAverage);
  $("proEndFitBtn").addEventListener("click", proApplyEnd);
  $("proTailMirror").addEventListener("change", (e) => { MIX.proTailMirror = e.target.checked; });
  $("proTailZoom").addEventListener("change", (e) => { MIX.proTailZoom = e.target.checked; });

  // 封面模式：生成封面（默认）/ 上传封面（单选）
  document.querySelectorAll('input[name="mixCoverMode"]').forEach((r) => r.addEventListener("change", () => {
    MIX.coverMode = r.value;
    MIX.useCover = true;
    $("mixCoverBox").classList.toggle("hidden", MIX.coverMode !== "generate");
    $("mixCoverUploadPanel").classList.toggle("hidden", MIX.coverMode !== "upload");
    mixCoverRefresh();
  }));
  $("mixCoverTitle").addEventListener("input", (e) => {
    MIX.coverTitle = e.target.value;
    if (MIX.coverLayered) { mixSetLayerTextByRole("title", MIX.coverTitle); mixRenderLayerList(); }
    mixCoverTextOverlay();
  });
  $("mixCoverSubtitle2").addEventListener("input", (e) => {
    MIX.coverSubtitle2 = e.target.value;
    if (MIX.coverLayered) { mixSetLayerTextByRole("sub", MIX.coverSubtitle2); mixRenderLayerList(); }
    mixCoverTextOverlay();
  });
  $("mixCoverSubtitle").addEventListener("input", (e) => {
    MIX.coverSubtitle = e.target.value;
    if (MIX.coverLayered) { mixSetLayerTextByRole("sub2", MIX.coverSubtitle); mixRenderLayerList(); }
    mixCoverTextOverlay();
  });
  $("mixSubtitleSwitch").addEventListener("change", (e) => {
    MIX.subtitle = e.target.checked;
    mixCoverTextOverlay();
  });
  $("mixSubtitleIndustry").addEventListener("change", (e) => {
    MIX.subtitleIndustry = e.target.value || "general";
    if (S.cfg) S.cfg.subtitle_industry = MIX.subtitleIndustry;
    api("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subtitle_industry: MIX.subtitleIndustry }),
    }).catch(() => {});
  });
  $("mixCoverCats").addEventListener("click", (e) => {
    const btn = e.target.closest(".ce-cat");
    if (!btn) return;
    $("mixCoverCats").querySelectorAll(".ce-cat").forEach((x) => x.classList.remove("active"));
    btn.classList.add("active");
    MIX.coverCat = btn.dataset.cat || "懒人封面";
    mixRenderCoverGrid();
  });
  // 封面模板列表：比例由「素材与方式 → 成片比例」联动决定（封面编辑区不再有独立比例选项卡）
  // B站式 竖排选项卡（模板/文字/贴纸）：切换左侧面板，右侧预览常显
  document.querySelectorAll(".ce-vtab-btn").forEach((tb) => tb.addEventListener("click", () => {
    switchCoverTab(tb.dataset.tab || "template");
    if (MIX.coverTab === "custom") mixRenderCustomGrid();
  }));
  if ($("mixCoverSaveBtn")) $("mixCoverSaveBtn").addEventListener("click", mixSaveCover);
  // 顶部小工具条：只服务「当前选中文字层」（title/sub/sub2 可分别点选），纯前端即时生效，不重载背景图
  function mixLayerOptsFromBar() {
    const o = {};
    const fam = $("mixFontFamily").value;
    if (fam) o.font = fam;
    const sz = $("mixFontSize").value;
    if (sz !== "" && sz != null) {
      const v = Number(sz);
      if (!isNaN(v) && v >= 0.03 && v <= 0.32) o.size = v;
    }
    const stk = $("mixFontStroke").value;
    if (stk !== "") o.stroke = Number(stk);
    o.bold = $("mixFontBold").checked; // 勾选=加粗（默认勾选），取消即取消
    return Object.keys(o).length ? o : null;
  }
  function mixOnStyleBarChange() {
    if (MIX.coverLayered) { mixApplyLayeredStyleBar(); return; }
    // 只合并样式字段，保留已拖动的位置（x/y 或字幕的 cx/cy）与颜色，避免改字体后文字跳回原位
    const role = MIX.coverActiveRole || "title";
    const patch = mixLayerOptsFromBar() || {};
    MIX.coverTextOpts = MIX.coverTextOpts || {};
    const next = Object.assign({}, MIX.coverTextOpts[role] || {}, patch);
    if (!$("mixFontFamily").value) delete next.font;
    if (!$("mixFontSize").value) delete next.size;
    if ($("mixFontStroke").value === "") delete next.stroke;
    MIX.coverTextOpts[role] = next;
    mixApplyLayerStyles(role);
  }
  ["mixFontFamily", "mixFontSize", "mixFontStroke"].forEach((id) => {
    $(id).addEventListener("input", mixOnStyleBarChange);
  });
  // 颜色：直接取色即时生效（无需自定义开关）
  $("mixFontColor").addEventListener("input", () => {
    if (MIX.coverLayered) { mixApplyLayeredStyleBar(); return; }
    const role = MIX.coverActiveRole || "title";
    MIX.coverTextOpts = MIX.coverTextOpts || {};
    MIX.coverTextOpts[role] = MIX.coverTextOpts[role] || {};
    MIX.coverTextOpts[role].color = $("mixFontColor").value;
    mixApplyLayerStyles(role);
  });
  $("mixFontBold").addEventListener("change", mixOnStyleBarChange);
  // 「添加文字」：工具条最左按钮 → 预览区添加一层可编辑文字并立即进入编辑
  const addTextBtn = $("mixAddText");
  if (addTextBtn) {
    addTextBtn.addEventListener("click", () => {
      if (MIX.coverLayered) mixAddLayeredLayer("text");
      else mixAddTextLayer();
    });
  }
  if ($("mixAddTextLayerBtn")) $("mixAddTextLayerBtn").addEventListener("click", () => mixAddLayeredLayer("text"));
  if ($("mixAddTagLayerBtn")) $("mixAddTagLayerBtn").addEventListener("click", () => mixAddLayeredLayer("tag"));
  if ($("mixAddLineLayerBtn")) $("mixAddLineLayerBtn").addEventListener("click", () => mixAddLayeredLayer("line"));
  if ($("mixAddRectLayerBtn")) $("mixAddRectLayerBtn").addEventListener("click", () => mixAddLayeredLayer("rect"));
  if ($("mixLayerDup")) $("mixLayerDup").addEventListener("click", mixDuplicateSelectedLayer);
  if ($("mixLayerUp")) $("mixLayerUp").addEventListener("click", () => mixMoveSelectedLayer(1));
  if ($("mixLayerDown")) $("mixLayerDown").addEventListener("click", () => mixMoveSelectedLayer(-1));
  if ($("mixLayerScale")) $("mixLayerScale").addEventListener("input", (e) => {
    const layer = (MIX.coverLayers || []).find((l) => l.id === MIX.coverLayerSelId);
    const pct = Number(e.target.value) || 100;
    if ($("mixLayerScaleVal")) $("mixLayerScaleVal").textContent = pct + "%";
    if (!layer) return;
    layer.scale = Math.max(0.5, Math.min(2, pct / 100));
    mixRenderLayeredCanvas();
  });
  if (!window.__mixDeleteKeyBound) {
    window.__mixDeleteKeyBound = true;
    document.addEventListener("keydown", (ev) => {
      if (ev.key !== "Delete") return;
      const ae = document.activeElement;
      const inCoverCanvas = !!(ae && ae.closest && ae.closest("#mixLayerCanvas"));
      const inTextLayer = !!(ae && ae.closest && ae.closest(".ce-txt-layer"));
      // 图层被选中后，Delete 删除整层；编辑文字时删字符用 Backspace。
      if (!inCoverCanvas && !inTextLayer && ae && (ae.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName))) return;
      if (MIX.coverLayered && MIX.coverLayerSelId) {
        ev.preventDefault();
        mixDeleteLayerById(MIX.coverLayerSelId);
        toast("已删除图层");
        return;
      }
      if (document.querySelector(".ce-txt-layer.ce-txt-active")) {
        ev.preventDefault();
        mixDeleteActiveTextLayer();
        toast("已删除图层");
      }
    });
  }
  if ($("mixBgCats")) $("mixBgCats").addEventListener("click", (e) => {
    const b = e.target.closest(".ce-cat");
    if (!b) return;
    $("mixBgCats").querySelectorAll(".ce-cat").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    MIX.coverBgCat = b.dataset.cat || "all";
    mixRenderBgGrid();
  });
  if ($("mixBgUpload")) $("mixBgUpload").addEventListener("click", async () => {
    const f = await pickFile("图片文件 (*.jpg;*.jpeg;*.png;*.webp)", "所有文件 (*.*)");
    if (!f) return;
    MIX.coverLayered = true;
    MIX.coverBg = f;
    MIX.coverBgOpts = { zoom: 1, x: 0, y: 0, brightness: 1 };
    MIX.coverUpload = "";
    MIX.coverTemplate = "";
    MIX.coverStyle = "";
    MIX.coverSrcMode = "layered";
    mixBgOptsSync();
    if (!(MIX.coverLayers || []).length) mixRenderLayerList();
    mixCoverRefresh();
    toast("已上传底图；可在「图层」里加文字、标签和装饰");
  });
  ["mixBgZoom", "mixBgX", "mixBgY", "mixBgBright"].forEach((id) => {
    const el = $(id);
    if (el) el.addEventListener("input", mixBgOptsRead);
  });
  if ($("mixBgReset")) $("mixBgReset").addEventListener("click", () => {
    MIX.coverBgOpts = { zoom: 1, x: 0, y: 0, brightness: 1 };
    mixBgOptsSync();
  });
  // B 站式选帧时间轴：点击缩略图选帧 + 左右拖动实时预览（上方封面预览联动）
  const framesBox = $("mixFramesBig");
  if (framesBox) {
    // 点选帧时强制回到「生成封面」模式，避免停留在上传封面模式导致预览不更新
    const ensureFrameMode = () => {
      MIX.useCover = true;
      MIX.coverMode = "generate";
      MIX.coverBaseFrame = true;
      MIX.coverSrcMode = "video";
      const gr = document.querySelector('input[name="mixCoverMode"][value="generate"]');
      if (gr) gr.checked = true;
      const box = $("mixCoverBox");
      if (box) box.classList.remove("hidden");
      const up = $("mixCoverUploadPanel");
      if (up) up.classList.add("hidden");
    };
    framesBox.addEventListener("click", (e) => {
      const th = e.target.closest(".ce-frame-thumb");
      if (!th) return;
      ensureFrameMode();
      framesBox.querySelectorAll(".ce-frame-thumb").forEach((x) => x.classList.remove("on"));
      th.classList.add("on");
      const t = Number(th.dataset.t) || 0;
      MIX.coverFrameT = t;
      // 明确切到「视频选帧」底图，避免停留在模板/上传图模式导致预览不更新
      MIX.coverSrcMode = "video";
      const info = $("mixFrameInfo2");
      if (info) info.textContent = `${t.toFixed(1)}s / ${MIX.coverVideoDur.toFixed(1)}s`;
      mixCoverRefresh();
    });
    // 拖动时间轴：mousedown 进入拖动，mousemove 实时换算时间选帧（封面预览防抖渲染）
    let _framesDrag = false, _framesRect = null, _framesTimer = null;
    const _onFramesMove = (clientX) => {
      if (!_framesRect || _framesRect.width <= 0 || !MIX.coverVideoDur) return;
      const ratio = Math.min(1, Math.max(0, (clientX - _framesRect.left) / _framesRect.width));
      const t = ratio * MIX.coverVideoDur;
      MIX.coverFrameT = t;
      MIX.coverSrcMode = "video";
      let best = -1, bd = Infinity;
      (MIX.coverFrames || []).forEach((f, i) => {
        const dd = Math.abs(f.t - t);
        if (dd < bd) { bd = dd; best = i; }
      });
      if (best >= 0) framesBox.querySelectorAll(".ce-frame-thumb").forEach((el, i) => el.classList.toggle("on", i === best));
      const info = $("mixFrameInfo2");
      if (info) info.textContent = `${t.toFixed(1)}s / ${MIX.coverVideoDur.toFixed(1)}s`;
      clearTimeout(_framesTimer);
      _framesTimer = setTimeout(() => { if (!_framesDrag) return; mixCoverRefresh(); }, 250);
    };
    framesBox.addEventListener("mousedown", (e) => {
      ensureFrameMode();
      _framesDrag = true;
      _framesRect = framesBox.getBoundingClientRect();
      _onFramesMove(e.clientX);
      e.preventDefault();
    });
    window.addEventListener("mousemove", (e) => { if (_framesDrag) _onFramesMove(e.clientX); });
    window.addEventListener("mouseup", () => { _framesDrag = false; });
    window.addEventListener("mouseleave", () => { _framesDrag = false; });
  }
  $("mixCoverRandom").addEventListener("change", (e) => { MIX.coverRandom = e.target.checked; });
  // 贴纸库：点选添加 / 点击已选移除
  const sg = $("mixStickerGrid");
  if (sg) {
    sg.innerHTML = MIX_STICKERS.map((ch) => `<button class="sticker-cell" data-char="${esc(ch)}">${ch}</button>`).join("");
    sg.addEventListener("click", (e) => {
      const b = e.target.closest(".sticker-cell");
      if (!b) return;
      const ch = b.dataset.char;
      const ex = MIX.coverStickers.findIndex((s) => s.char === ch);
      if (ex >= 0) { MIX.coverStickers.splice(ex, 1); }
      else {
        const pos = _stickerPos[_stickerSlot % _stickerPos.length];
        _stickerSlot++;
        MIX.coverStickers.push({ char: ch, x: pos.x, y: pos.y, size: 0.11, color: "#FFFFFF", shadow: 1 });
      }
      renderStickerPicks();
      mixCoverStickerOverlay();
    });
  }
  renderStickerPicks();
  stickerInit();
  bindCoverStickerLayer();
  bindCeTextLayers();
  // 初始化一次文字/字幕层显隐，保证首屏与工具条开关状态一致
  mixCoverTextOverlay();

  $("btnMixGenerate").addEventListener("click", mixGenerate);
  restoreMixTasks();
  renderMixTasks();
  const mixTaskClearDone = $("mixTaskClearDone");
  if (mixTaskClearDone) {
    mixTaskClearDone.addEventListener("click", () => {
      const finished = MIX.mixTasks.filter(t => t.status === "done" || t.status === "failed");
      if (!finished.length) {
        toast("没有已完成或失败的任务", true);
        return;
      }
      MIX.mixTasks = MIX.mixTasks.filter(t => !(t.status === "done" || t.status === "failed"));
      renderMixTasks();
      toast(`已清空 ${finished.length} 条已完成/失败任务`);
    });
  }
  // 生成数量：只允许整数按键（小数点/字母/符号直接拦截），oninput 兜底去非数字
  const _mixCountEl = $("mixCount");
  if (_mixCountEl) {
    _mixCountEl.addEventListener("keydown", (e) => {
      if (e.key.length === 1 && !/[0-9]/.test(e.key)) e.preventDefault();
    });
    _mixCountEl.addEventListener("paste", (e) => {
      e.preventDefault();
      const txt = (e.clipboardData || window.clipboardData).getData("text").replace(/[^0-9]/g, "");
      _mixCountEl.value = txt;
    });
  }

  // 封面默认生成（可切换为上传封面）：初始即展开封面设计区
  const genRadio = document.querySelector('input[name="mixCoverMode"][value="generate"]');
  if (genRadio) genRadio.checked = true;
  MIX.coverMode = "generate";
  $("mixCoverBox").classList.remove("hidden");
  $("mixCoverUploadPanel").classList.add("hidden");

  loadMixCovers();
  loadCustomCovers();
  loadMixBgm();
  mixBgmBind();
  fillMixVoiceSelect();
}

/* ---------- 封面左侧竖排选项卡切换（常用封面/模板/文字/贴纸） ---------- */
function switchCoverTab(tab) {
  MIX.coverTab = tab || "custom";
  document.querySelectorAll(".ce-vtab-btn").forEach((x) => {
    x.classList.toggle("active", (x.dataset.tab || "template") === MIX.coverTab);
  });
  document.querySelectorAll(".ce-lib-main .ce-panel").forEach((p) => p.classList.add("hidden"));
  const p = document.querySelector(".ce-lib-main .ce-panel-" + MIX.coverTab);
  if (p) p.classList.remove("hidden");
  if (MIX.coverTab === "bg") mixRenderBgGrid();
  if (MIX.coverTab === "layers") mixRenderLayerList();
}

/* ---------- 字幕样式：并入封面编辑区（第 4 个可拖拽文字层） ---------- */
function mixSubSubtitleStyle() {
  const o = (MIX.coverTextOpts || {}).subtitle || {};
  const meta = CE_ROLE_META.subtitle;
  return {
    font: o.font || "msyh",
    size: o.size != null ? Number(o.size) : meta.defSize,
    color: o.color || "#ffffff",
    stroke: o.stroke != null ? Number(o.stroke) : 0.015,
    bold: !!o.bold,
    cx: o.cx != null ? Number(o.cx) : meta.defCx,
    cy: o.cy != null ? Number(o.cy) : meta.defCy,
  };
}
/* ---------- 我的常用封面（保存过的自定义模板） ---------- */
async function loadCustomCovers() {
  try {
    const d = await api("/api/mix/custom-covers");
    MIX.customCovers = (d && d.covers) || [];
  } catch (e) {
    MIX.customCovers = MIX.customCovers || [];
  }
  mixRenderCustomGrid();
}

function mixRenderCustomGrid() {
  const grid = $("mixCustomGrid");
  const empty = $("mixCustomEmpty");
  const cnt = $("mixCustomCount");
  if (!grid) return;
  const all = MIX.customCovers || [];
  const coverRatio = MIX.coverRatio || "9:16";
  const items = all.filter((it) => (it.ratio || "16:9") === coverRatio);
  if (cnt) cnt.textContent = items.length;
  if (empty) {
    empty.classList.toggle("hidden", items.length > 0);
    empty.textContent = all.length
      ? ("当前 " + coverRatio + " 下没有自定义封面，做一版封面并保存，就会出现在这里。")
      : "还没有自定义封面。在右侧做一版封面后点「保存封面」，就会出现在这里，随时一键套用。";
  }
  grid.innerHTML = "";
  items.forEach((it) => {
    const ratio = it.ratio === "9:16" ? "9:16" : "16:9";
    const card = document.createElement("div");
    card.className = "cover-item ce-cover-item custom-cover-item is-" + (ratio === "9:16" ? "916" : "169")
      + (MIX.customCoverId === it.id ? " active" : "");
    card.dataset.id = it.id;
    const img = document.createElement("img");
    img.src = "/" + it.preview;
    img.alt = it.name || "自定义封面";
    img.loading = "lazy";
    card.appendChild(img);

    const del = document.createElement("button");
    del.className = "custom-cover-del";
    del.title = "删除这张自定义封面";
    del.textContent = "×";
    del.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      if (!confirm("删除这张自定义封面？（不影响已生成的视频）")) return;
      try {
        await api("/api/mix/cover-template-del", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: it.id }),
        });
        if (MIX.customCoverId === it.id) MIX.customCoverId = "";
        toast("已删除");
        await loadCustomCovers();
      } catch (e) {}
    });
    card.appendChild(del);
    card.addEventListener("click", () => mixApplyCustomCover(it));
    grid.appendChild(card);
  });
}

function mixApplyCustomCover(it) {
  MIX.customCoverId = it.id;
  MIX.coverLayered = !!(it.layers && it.layers.length);
  MIX.coverLayers = mixNormalizeLayers(it.layers || [], it.id || "custom");
  MIX.coverLayerTpl = MIX.coverLayered ? (it.template_id || "custom") : "";
  MIX.coverBg = MIX.coverLayered ? (it.bg || "") : "";
  MIX.coverBgOpts = MIX.coverLayered ? (it.bg_opts || { zoom: 1, x: 0, y: 0, brightness: 1 }) : { zoom: 1, x: 0, y: 0, brightness: 1 };
  MIX.coverTemplate = MIX.coverLayered ? "" : (it.template || "");
  MIX.coverUpload = MIX.coverLayered ? "" : (it.bg || "");
  MIX.coverVideo = MIX.coverLayered ? "" : (it.video || "");
  MIX.coverFrameT = MIX.coverLayered ? 0 : (it.frame_t || 0);
  MIX.coverTitle = it.title || "";
  MIX.coverSubtitle2 = it.subtitle || "";
  MIX.coverSubtitle = it.subtitle2 || "";
  MIX.coverStickers = MIX.coverLayered ? [] : (it.stickers || []);
  MIX.coverTextOpts = MIX.coverLayered ? null : (it.text_opts || null);
  MIX.coverStyle = MIX.coverLayered ? "" : (it.template_id || "");
  if (MIX.coverLayered) MIX.coverSrcMode = "layered";
  const firstLayer = (MIX.coverLayers || []).find((l) => l.type === "text" || l.type === "tag");
  MIX.coverLayerSelId = firstLayer ? firstLayer.id : "";
  // 比例不一致时同步切换到该封面的比例
  if (it.ratio && it.ratio !== MIX.coverRatio) {
    MIX.ratio = it.ratio;
    MIX.coverRatio = it.ratio;
    document.querySelectorAll("#mixRatioBar .ratio-btn[data-ratio]").forEach((x) => {
      x.classList.toggle("active", x.dataset.ratio === it.ratio);
    });
    mixRenderCoverGrid();
    mixCoverTextOverlay();
    toast("已切换到 " + it.ratio + " 画幅");
  }
  const tv = $("mixCoverTitle");
  if (tv) tv.value = MIX.coverTitle;
  const st2 = $("mixCoverSubtitle2");
  if (st2) st2.value = MIX.coverSubtitle2;
  const st1 = $("mixCoverSubtitle");
  if (st1) st1.value = MIX.coverSubtitle;
  mixRenderCustomGrid();
  if (typeof mixCoverStickerOverlay === "function") { try { mixCoverStickerOverlay(); } catch (e) {} }
  if (typeof mixApplyLayerStyles === "function") { try { mixApplyLayerStyles(); } catch (e) {} }
  mixRenderLayeredCanvas();
  mixRenderLayerList();
  if (MIX.coverLayerSelId) mixSetActiveLayer(MIX.coverLayerSelId);
  mixBgOptsSync();
  mixCoverRefresh();
  toast("已套用自定义封面：" + (it.name || "未命名") );
}

async function mixSaveCover() {
  const btn = $("mixCoverSaveBtn");
  if (MIX.coverMode === "upload") {
    toast("当前是「上传封面图片」模式，上传的图片本身就是封面，无需保存模板", true);
    return;
  }
  if (!MIX.coverTemplate && !MIX.coverUpload && !MIX.coverVideo && !MIX.coverBg) {
    toast("请先选一个模板、上传底图，或在右侧选一帧画面，再保存封面", true);
    return;
  }
  const oldHtml = btn ? btn.innerHTML : "";
  if (btn) { btn.disabled = true; btn.innerHTML = "保存中…"; }
  try {
    // 分层模式底图口径必须与预览一致：选中视频帧 > 上传底图 > 模板自带底图
    const useFrame = !!(MIX.coverLayered && MIX.coverBaseFrame && MIX.coverVideo);
    let saveBg = MIX.coverLayered ? (MIX.coverBg || "") : (MIX.coverMode === "generate" ? (MIX.coverUpload || "") : "");
    if (useFrame) {
      // 选帧当底图：以当前帧为准，先取该帧的稳定图片地址一并存进模板，套用时不再依赖原视频
      saveBg = "";
      try {
        const fr = await fetch("/api/mix/cover-render", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ mode: "bg", video: MIX.coverVideo, frame_t: MIX.coverFrameT || 0 }),
        });
        const fd = await fr.json().catch(() => ({}));
        if (fd && fd.ok && fd.url) saveBg = fd.url;
      } catch (e) {}
    }
    const body = {
      template: MIX.coverLayered ? "layered" : (MIX.coverTemplate || ""),
      template_id: MIX.coverLayered ? (MIX.coverLayerTpl || "layered") : (MIX.coverStyle || ""),
      bg: saveBg,
      video: MIX.coverLayered ? (useFrame ? MIX.coverVideo : "") : (MIX.coverVideo || ""),
      frame_t: MIX.coverLayered ? (useFrame ? (MIX.coverFrameT || 0) : 0) : (MIX.coverFrameT || 0),
      ratio: MIX.coverRatio || "16:9",
      title: MIX.coverTitle || "",
      subtitle: MIX.coverSubtitle2 || "",
      subtitle2: MIX.coverSubtitle || "",
      stickers: MIX.coverLayered ? [] : (MIX.coverStickers || []),
      text_opts: MIX.coverLayered ? {} : (MIX.coverTextOpts || {}),
      layers: MIX.coverLayered ? (MIX.coverLayers || []) : [],
      layered: !!MIX.coverLayered,
      bg_opts: MIX.coverLayered ? (MIX.coverBgOpts || {}) : {},
    };
    const d = await api("/api/mix/cover-template-save", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (d && d.ok) {
      toast("已保存到「自定义封面」，以后一键套用");
      await loadCustomCovers();
      switchCoverTab("custom");
    }
  } catch (e) {
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = oldHtml; }
  }
}

/* ---------- 背景音乐 ---------- */
async function loadMixBgm() {
  try {
    const d = await api("/api/mix/bgm");
    MIX.bgmList = (d && d.bgm) || [];
    const cnt = $("mixBgmCount");
    if (cnt) cnt.textContent = MIX.bgmList.length;
    const cnt2 = $("mixBgmCount2");
    if (cnt2) cnt2.textContent = MIX.bgmList.length;
    const sel = $("mixBgmSel");
    if (!sel) return;
    sel.innerHTML = '<option value="">请选择曲目（不选则不配乐）</option>';
    if (!MIX.bgmList.length) {
      MIX.bgmFile = ""; MIX.bgmOn = false; mixBgmSync();
      return;
    }
    // 按分类分组显示
    const byCat = {};
    MIX.bgmList.forEach((b) => { (byCat[b.cat] = byCat[b.cat] || []).push(b); });
    Object.keys(byCat).forEach((cat) => {
      const g = document.createElement("optgroup");
      g.label = cat;
      byCat[cat].forEach((b) => {
        const o = document.createElement("option");
        o.value = b.file;
        o.textContent = b.name;
        g.appendChild(o);
      });
      sel.appendChild(g);
    });
    // 默认：背景音乐开启 + 智能匹配（自定义下拉留空，切到自定义再选）
    if (MIX.bgmMode !== "custom") {
      MIX.bgmOn = true;
      sel.value = "";
      mixBgmSync();
    } else {
      mixBgmSync();
    }
  } catch (e) {}
}

function mixBgmSync() {
  const sel = $("mixBgmSel");
  const play = $("mixBgmPlay");
  const vol = $("mixBgmVol");
  if (!sel) return;
  if (MIX.bgmMode === "custom") {
    // 自定义：选曲即启用，清空即关闭
    const has = !!sel.value;
    MIX.bgmFile = sel.value || "";
    MIX.bgmOn = has;
    if ($("mixBgmEnable")) $("mixBgmEnable").checked = has;
    if (play) play.disabled = !has;
    if (vol) vol.disabled = !has;
    if (sel) sel.disabled = !MIX.bgmList.length;
  } else {
    // 智能：曲目由后台抽，下拉框不参与
    MIX.bgmFile = "";
    sel.disabled = true;
    if (play) play.disabled = true;
    if (vol) vol.disabled = !MIX.bgmOn;
  }
}
function mixBgmBind() {
  const selEl = $("mixBgmSel"), playEl = $("mixBgmPlay"), progEl = $("mixBgmProg"), timeEl = $("mixBgmTime");
  const volEl = $("mixBgmVol"), volValEl = $("mixBgmVolVal");
  if (!selEl) return;
  const applyVol = () => {
    const v = Math.max(5, Math.min(100, Math.round(Number(volEl.value) || 20)));
    MIX.bgmVolume = v;
    if (volValEl) volValEl.textContent = v + "%";
    if (window.__bgmAudio) window.__bgmAudio.volume = v / 100;
  };
  if (volEl) {
    volEl.value = MIX.bgmVolume || 20;
    applyVol();
    volEl.addEventListener("input", applyVol);
  }
  selEl.addEventListener("change", () => {
    MIX.bgmFile = selEl.value || "";
    stopMixBgmPreview();   // 切换曲目（含切回无音乐）：试听立即归零
    mixBgmSync();
    if (!MIX.bgmFile && progEl) { progEl.disabled = true; progEl.value = 0; }
    if (!MIX.bgmFile && timeEl) timeEl.textContent = "0:00";
  });
  progEl.addEventListener("input", () => {
    if (!window.__bgmAudio || !isFinite(window.__bgmAudio.duration) || window.__bgmAudio.duration <= 0) return;
    const t = window.__bgmAudio.duration * (Number(progEl.value) || 0) / 100;
    window.__bgmAudio.currentTime = t;   // 拖动进度条真正跳转到对应时间点
    if (timeEl) timeEl.textContent = fmtMixBgmTime(t) + " / " + fmtMixBgmTime(window.__bgmAudio.duration);
  });
  playEl.addEventListener("click", () => {
    if (!MIX.bgmFile) return;
    // 播放 / 暂停 切换
    if (window.__bgmAudio) {
      if (window.__bgmAudio.paused) {
        window.__bgmAudio.play().catch(() => {});
        setMixBgmPlayState("暂停");
      } else {
        window.__bgmAudio.pause();
        setMixBgmPlayState("播放");
      }
      return;
    }
    const a = new Audio("/" + MIX.bgmFile);
    a.volume = (MIX.bgmVolume || 20) / 100;
    a.play().catch(() => {});
    window.__bgmAudio = a;
    setMixBgmPlayState("暂停");
    if (progEl) { progEl.disabled = false; progEl.value = 0; }
    a.onloadedmetadata = () => {
      if (progEl) progEl.max = 100;
      if (timeEl) timeEl.textContent = "0:00 / " + fmtMixBgmTime(a.duration);
    };
    a.ontimeupdate = () => {
      if (progEl && a.duration) progEl.value = (a.currentTime / a.duration) * 100;
      if (timeEl) timeEl.textContent = fmtMixBgmTime(a.currentTime) + " / " + fmtMixBgmTime(a.duration);
    };
    a.onended = () => {
      window.__bgmAudio = null;
      setMixBgmPlayState("播放");
      if (progEl) { progEl.disabled = true; progEl.value = 0; }
      if (timeEl) timeEl.textContent = "0:00";
    };
  });
}
function setMixBgmPlayState(txt) {
  const playEl = $("mixBgmPlay");
  if (!playEl) return;
  const tEl = $("mixBgmPlayTxt");
  if (tEl) tEl.textContent = txt;
  const use = playEl.querySelector("use");
  if (use) use.setAttribute("href", txt === "暂停" ? "#i-pause" : "#i-play");
}
function stopMixBgmPreview() {
  if (window.__bgmAudio) { window.__bgmAudio.pause(); window.__bgmAudio = null; }
  setMixBgmPlayState("播放");
  const progEl = $("mixBgmProg");
  if (progEl) { progEl.disabled = true; progEl.value = 0; }
  const timeEl = $("mixBgmTime");
  if (timeEl) timeEl.textContent = "0:00";
}
function fmtMixBgmTime(sec) {
  if (!isFinite(sec) || sec < 0) return "0:00";
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return m + ":" + String(s).padStart(2, "0");
}

function mixOnEnter() {
  if (!$("mixVoiceSelect").options.length) fillMixVoiceSelect();
  if (MIX.covers.length) mixRenderCoverGrid();
  ensureMixLazy();
}

// 进入混剪页固定为「懒人混剪」且完整展开，不折叠
function ensureMixLazy() {
  MIX.seg = "lazy";
  document.querySelectorAll("#tab-mix .seg-btn[data-seg]").forEach((b) => {
    b.classList.toggle("active", b.dataset.seg === "lazy");
  });
  const lazy = $("mixLazy"), pro = $("mixPro");
  if (lazy) lazy.classList.remove("hidden");
  if (pro) pro.classList.add("hidden");
  mixDiffCheck();
}

function setMixAudioMode(m) {
  if (m === "tts" && !TEMP_HIDE_SUB_PROMPTS) { showTtsPaidNotice(); return; }
  MIX.mode = m;
  $("mixModeTts").classList.toggle("active", m === "tts");
  $("mixModeAudio").classList.toggle("active", m === "audio");
  if ($("mixModeRec")) $("mixModeRec").classList.toggle("active", m === "rec");
  $("mixTtsPanel").classList.toggle("hidden", m !== "tts");
  $("mixAudioPanel").classList.toggle("hidden", m !== "audio");
  if ($("mixRecPanel")) $("mixRecPanel").classList.toggle("hidden", m !== "rec");
  if (m !== "rec" && MIX.recState === "recording") mixRecStop();
}

function onMixTextInput() {
  const text = $("mixText").value;
  $("mixCharCount").textContent = `${text.length} 字`;
  const est = text.trim() ? Math.max(1, Math.round(text.length / 4.5)) : 0;
  $("mixEstHint").textContent = est ? `预计朗读约 ${est} 秒` : "请输入文案";
  MIX.audioSec = est;
  MIX.audioApprox = !!est;
  mixDiffCheck();
}

// ===== 爆款链接 → 文案 → 改写 =====
const MIX_NEED_OPEN_MSG = "「爆款链接改写」涉及云端算力（视频语音转文字 + AI 改写），需联系客服开通后使用。\n客服微信：dajing182";

function setMixSrcMode(mode) {
  let want = mode === "link" ? "link" : "self";
  if (want === "link" && !(S.cfg && S.cfg.admin_mode)) {
    showNotice("该功能需开通", MIX_NEED_OPEN_MSG);
    want = "self";
  }
  document.querySelectorAll("#mixSrcSwitch .seg-btn").forEach((x) => {
    x.classList.toggle("active", x.dataset.srcmode === want);
  });
  MIX.srcMode = want;
  const isLink = want === "link";
  $("mixLinkPanel").classList.toggle("hidden", !isLink);
  const lbl = $("mixTextLabel");
  if (lbl) lbl.textContent = isLink ? "改写后的文案（可编辑）" : "文案内容";
  $("mixText").placeholder = isLink
    ? "改写稿会出现在这里，可直接修改后再生成"
    : "输入混剪视频的文案，将合成为配音";
}

function mixLinkStatus(text, isErr) {
  const el = $("mixLinkStatus");
  if (!el) return;
  el.textContent = text || "";
  el.style.color = isErr ? "var(--danger, #d9534f)" : "";
}

function mixOriginPlaceholder(text) {
  const el = $("mixOriginText");
  if (!el) return;
  el.textContent = text || "";
  el.style.color = "#98a2b3";
}

function mixOriginShow(text) {
  const el = $("mixOriginText");
  if (!el) return;
  el.textContent = text || "";
  el.style.color = "";
}

function mixFriendlyErr(msg) {
  const s = String(msg || "");
  if (/Arrearage|欠费|overdue/i.test(s)) return "模型账号余额不足（欠费），请到「设置」充值或更换 API Key 后再试";
  if (/InvalidApiKey|Unauthorized|401/i.test(s)) return "API Key 无效，请到「设置」检查";
  if (/Throttling|rate limit|429/i.test(s)) return "请求太频繁，稍等十几秒再试";
  return s || "识别失败，请稍后重试";
}

function isChannelsLink(url) {
  return /(channels\.weixin\.qq\.com|finder\.video\.qq\.com|weixin\.qq\.com\/sph|视频号)/i.test(url || "");
}

// 统一 POST：保留后端 message 原文，避免被 api() 的通用报错吞掉具体原因
async function mixPost(url, payload) {
  try {
    const r = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const d = await r.json().catch(() => ({}));
    return d || {};
  } catch (e) {
    return { ok: false, message: "网络错误：" + (e.message || e) };
  }
}

async function mixExtractLink() {
  const url = $("mixLinkInput").value.trim();
  if (!url) { toast("请先粘贴视频链接", true); return; }
  if (isChannelsLink(url)) {
    toast("暂时无法识别视频号视频，请换抖音、小红书或 B站链接", true);
    mixLinkStatus("暂时无法识别视频号视频（视频号链接只能微信内打开），请换抖音、小红书或 B站链接", true);
    return;
  }
  const btn = $("mixLinkExtract");
  if (btn.disabled) return;
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "识别中…";
  mixLinkStatus("正在读取视频文案，链接里没有文字时会自动转语音，约需 30–90 秒…", false);
  mixOriginPlaceholder("正在识别…");
  MIX.originText = "";
  $("mixOriginChars").textContent = "";
  $("mixRewriteMeta").textContent = "";
  try {
    const d = await mixPost("/api/text/extract", { url });
    if (!d.ok) {
      if (d.need_open) { showNotice("该功能需开通", d.message); mixLinkStatus(d.message, true); return; }
      const msg = mixFriendlyErr(d.message || "没识别出文案");
      mixLinkStatus(msg, true);
      mixOriginPlaceholder("没识别到文案");
      toast(msg, true);
      return;
    }
    MIX.linkUrl = url;
    MIX.linkPlatform = d.platform_name || "";
    MIX.originText = d.text || "";
    mixOriginShow(MIX.originText);
    $("mixOriginChars").textContent = `${MIX.originText.length} 字`;
    const bits = [`已识别「${d.platform_name}」`, "文案来自视频语音识别", `${MIX.originText.length} 字`];
    mixLinkStatus(bits.join(" · "), false);
    await mixRewriteText(true);
  } catch (e) {
    mixLinkStatus("识别失败：" + (e.message || e), true);
    toast("识别失败：" + (e.message || e), true);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function mixRewriteText(auto) {
  // 没有识别过链接时，把用户已写的文案视为原文，同时同步到原文对照框
  if (!MIX.originText) {
    const cur = $("mixText").value.trim();
    if (cur) {
      MIX.originText = cur;
      mixOriginShow(cur);
      $("mixOriginChars").textContent = `${cur.length} 字`;
    }
  }
  const src = MIX.originText || $("mixText").value.trim();
  if (!src) { toast("先识别一条爆款链接，或在文案框里写好原文", true); return; }
  const btn = $("mixRewriteBtn");
  if (btn.disabled) return;
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "改写中…";
  $("mixRewriteMeta").textContent = auto ? "正在按反抄袭规则改写…" : "正在重新改写…";
  try {
    const d = await mixPost("/api/text/rewrite", {
      text: src,
      strength: $("mixRewriteStrength").value,
      industry: $("mixIndustry").value,
      platform: MIX.linkPlatform || "",
    });
    if (!d.ok) {
      if (d.need_open) { showNotice("该功能需开通", d.message); return; }
      const msg = mixFriendlyErr(d.message || "改写失败");
      $("mixRewriteMeta").textContent = msg;
      toast(msg, true);
      return;
    }
    MIX.rewriteText = d.text || "";
    $("mixText").value = MIX.rewriteText;
    onMixTextInput();
    const sim = d.similarity || { rate: 0, samples: [] };
    const safe = sim.rate <= 5;
    $("mixRewriteMeta").innerHTML = `改写完成 ${d.chars} 字 · 结构保留 · 与原文 8 字连续重合 <b>${sim.rate}%</b> ${safe ? "（安全）" : "（偏高，建议手动再改两句）"}`;
    toast(auto ? "文案已改写，可直接修改后生成" : "已重新改写");
  } catch (e) {
    $("mixRewriteMeta").textContent = mixFriendlyErr(e.message || e);
    toast(mixFriendlyErr(e.message || e), true);
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

async function handleMixAudioFile(file, opts) {
  if (!file) return;
  const quiet = !!(opts && opts.silent);
  const fd = new FormData();
  fd.append("file", file);
  if (!quiet) toast("正在上传音频…");
  try {
    const d = await api("/api/upload-audio", { method: "POST", body: fd });
    MIX.audioRel = d.rel || "";
    MIX.audioName = file.name;
    MIX.mode = "rec" === MIX.mode ? "rec" : "audio";
    setMixAudioMode(MIX.mode);
    if (MIX.mode === "audio") {
      $("mixAudioDropText").textContent = "已上传：" + file.name;
      $("mixAudioDrop").classList.add("picked");
    }
    const dur = await api("/api/mix/audio-duration", { method: "POST", body: JSON.stringify({ rel: MIX.audioRel }), headers: { "Content-Type": "application/json" } });
    if (dur && dur.ok) {
      MIX.audioSec = dur.seconds || 0;
      MIX.audioApprox = false;
      if (MIX.mode === "audio") $("mixAudioDropText").textContent = `已上传：${file.name}（${dur.duration}s）`;
    }
    mixDiffCheck();
    if (!quiet) toast("音频上传成功");
  } catch (e) { toast("音频上传失败", true); }
}

/* ---------- 现场录制：本地录音 → WAV → 上传（不消耗任何云端额度） ---------- */
function mixRecFmt(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  return String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
}
function mixRecUi() {
  const btn = $("mixRecBtn"), txt = $("mixRecBtnTxt"), time = $("mixRecTime"), hint = $("mixRecHint");
  if (!btn) return;
  const rec = MIX.recState === "recording";
  btn.classList.toggle("recording", rec);
  if (txt) txt.textContent = rec ? "停止录制" : (MIX.recState === "done" ? "重新录制" : "开始录制");
  if (time) time.textContent = mixRecFmt(MIX.recSeconds);
  if (hint) {
    if (rec) hint.textContent = MIX.recSeconds >= 240 ? "已超过 4 分钟，建议控制在 4 分钟内（文件过大可能上传失败）" : "正在录音…说完再点一次结束";
    else if (MIX.recState === "done") hint.textContent = "已录好，可试听；换素材模式或点「重新录制」会覆盖";
    else hint.textContent = "点「开始录制」后直接说话，再点一次结束并自动上传";
  }
  if ($("mixRecReset")) $("mixRecReset").disabled = MIX.recState !== "done";
}
async function mixRecToggle() {
  if (MIX.recState === "recording") { mixRecStop(); return; }
  try {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      toast("当前环境不支持麦克风录音，请改用上传音频", true); return;
    }
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    MIX.recStream = stream;
    MIX.recChunks = [];
    const types = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
    let mime = "";
    for (const t of types) { if (window.MediaRecorder && MediaRecorder.isTypeSupported(t)) { mime = t; break; } }
    const mr = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    MIX.recMediaRecorder = mr;
    mr.ondataavailable = (e) => { if (e.data && e.data.size) MIX.recChunks.push(e.data); };
    mr.onstop = () => { mixRecHandleStop(); };
    mr.start(250);
    MIX.recState = "recording";
    MIX.recSeconds = 0;
    mixRecUi();
    clearInterval(MIX.recTimer);
    MIX.recTimer = setInterval(() => { MIX.recSeconds += 1; mixRecUi(); }, 1000);
    toast("开始录音，说完再点一次结束");
  } catch (e) {
    toast("没有拿到麦克风权限，请先在系统里允许麦克风访问", true);
  }
}
function mixRecStop() {
  clearInterval(MIX.recTimer);
  MIX.recTimer = null;
  const mr = MIX.recMediaRecorder;
  if (mr && mr.state !== "inactive") { try { mr.stop(); } catch (e) {} }
  if (MIX.recStream) { MIX.recStream.getTracks().forEach((t) => t.stop()); MIX.recStream = null; }
}
async function mixRecHandleStop() {
  const blob = new Blob(MIX.recChunks || [], { type: (MIX.recChunks[0] && MIX.recChunks[0].type) || "audio/webm" });
  MIX.recChunks = [];
  MIX.recMediaRecorder = null;
  if (!blob.size) { MIX.recState = "idle"; mixRecUi(); toast("没录到声音，请重试", true); return; }
  if (MIX.recSeconds < 1) MIX.recSeconds = 1;
  try {
    if ($("mixRecHint")) $("mixRecHint").textContent = "正在转成音频并上传…";
    const wav = await mixBlobToWav(blob);
    MIX.recBlob = wav;
    MIX.audioName = "现场录制.wav";
    const sec = MIX.recSeconds;
    await handleMixAudioFile(new File([wav], "现场录制.wav", { type: "audio/wav" }), { silent: true });
    MIX.recState = "done";
    mixRecUi();
    const box = $("mixRecPicked");
    if (box) {
      box.classList.remove("hidden");
      const url = URL.createObjectURL(wav);
      const pl = $("mixRecPlayer");
      if (pl) pl.src = url;
      const tx = $("mixRecPickedTxt");
      if (tx) tx.textContent = "已录制 " + mixRecFmt(sec) + " · 已作为配音";
    }
    toast("录音已上传，可直接生成");
  } catch (e) {
    MIX.recState = "idle"; mixRecUi();
    toast("录音处理失败：" + (e.message || ""), true);
  }
}
function mixRecReset() {
  MIX.recState = "idle";
  MIX.recSeconds = 0;
  MIX.recBlob = null;
  if ($("mixRecPicked")) $("mixRecPicked").classList.add("hidden");
  const pl = $("mixRecPlayer");
  if (pl) { pl.pause(); pl.removeAttribute("src"); }
  mixRecUi();
}
async function mixBlobToWav(blob) {
  const buf = await blob.arrayBuffer();
  const AC = window.AudioContext || window.webkitAudioContext;
  const ctx = new AC();
  const audio = await ctx.decodeAudioData(buf.slice(0));
  const ch = Math.min(2, audio.numberOfChannels);
  const rate = audio.sampleRate;
  const frames = audio.length;
  const dataSize = frames * ch * 2;
  const out = new ArrayBuffer(44 + dataSize);
  const view = new DataView(out);
  const ws = (off, s) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };
  ws(0, "RIFF"); view.setUint32(4, 36 + dataSize, true); ws(8, "WAVE"); ws(12, "fmt ");
  view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, ch, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * ch * 2, true);
  view.setUint16(32, ch * 2, true); view.setUint16(34, 16, true);
  ws(36, "data"); view.setUint32(40, dataSize, true);
  const chans = [];
  for (let c = 0; c < ch; c++) chans.push(audio.getChannelData(c));
  let off = 44;
  for (let i = 0; i < frames; i++) {
    for (let c = 0; c < ch; c++) {
      const s = Math.max(-1, Math.min(1, chans[c][i]));
      view.setInt16(off, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      off += 2;
    }
  }
  try { ctx.close(); } catch (e) {}
  return new Blob([out], { type: "audio/wav" });
}

function proFmt(sec) {
  return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
}

function proGroups() {
  return MIX.pro.slice(0, MIX.proCount);
}

function proSum() {
  return proGroups().reduce((n, g) => n + (Math.round(Number(g.sec) || 0)), 0);
}

function mixVideoSec() {
  if (MIX.seg === "lazy") return 0; // 懒人 = 音频定长
  return proSum();
}

const PRO_SEG_CN = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十",
  "十一", "十二", "十三", "十四", "十五", "十六", "十七", "十八", "十九", "二十"];

function proSegLabel(i) {
  return "分镜" + (PRO_SEG_CN[i] || String(i + 1));
}

function proNeedCount(audio) {
  return Math.max(3, Math.min(20, Math.ceil(audio / 120)));
}

function proStatus() {
  const count = MIX.proCount;
  const audio = Math.round(Number(MIX.audioSec) || 0);
  const sum = proSum();
  const capacity = count * 120;
  const approx = MIX.audioApprox ? "预计音频" : "音频";
  const need = proNeedCount(audio);
  if (!audio) {
    return {
      kind: "wait", badge: "等待音频",
      title: "还没生成或上传音频",
      msg: "先在上方输入文案或上传音频，系统会自动计算总时长和差额。",
      mode: "wait"
    };
  }
  if (sum === audio) {
    return {
      kind: "ok", badge: "已对齐",
      title: `${approx}与分镜时长正好一致`,
      msg: MIX.proFitNote || `当前 ${proFmt(sum)} / ${sum} 秒，可以直接生成。`,
      mode: "ok"
    };
  }
  if (need > 20 || audio > 2400) {
    return {
      kind: "error", badge: "超过最大分镜数",
      title: `音频 ${proFmt(audio)} / ${audio} 秒，超过 20 个分镜上限`,
      msg: `20 个分镜最多容纳 ${proFmt(2400)} / 2400 秒，当前音频装不下，请换更短的音频。`,
      mode: "disabled"
    };
  }
  if (audio > capacity) {
    return {
      kind: "error", badge: `需要 ${need} 个分镜`,
      title: `当前 ${count} 个分镜最多 ${proFmt(capacity)} / ${capacity} 秒`,
      msg: `${approx} ${proFmt(audio)} / ${audio} 秒，当前分镜数装不下。点击任一方案会先自动增至 ${need} 个分镜，再执行对齐。`,
      mode: "resize", need
    };
  }
  if (audio < count) {
    if (audio < 3) {
      return {
        kind: "error", badge: "音频过短",
        title: `音频 ${proFmt(audio)} / ${audio} 秒，不足 3 秒`,
        msg: "最少要分 3 个分镜，每个分镜至少 1 秒；当前音频连 3 秒都不到，无法处理，请换更长的音频。",
        mode: "disabled"
      };
    }
    const fitCount = Math.max(3, Math.floor(audio));
    return {
      kind: "error", badge: "音频过短",
      title: `音频 ${proFmt(audio)} / ${audio} 秒，少于当前分镜数`,
      msg: `每个分镜至少 1 秒，当前 ${count} 个分镜至少需要 ${count} 秒。请把分镜数减到 ${fitCount} 个，或换更长的音频。`,
      mode: "disabled"
    };
  }
  if (sum < audio) {
    const gap = audio - sum;
    return {
      kind: "warn", badge: `还差 ${gap} 秒`,
      title: `分镜合计 ${proFmt(sum)}，${approx} ${proFmt(audio)}`,
      msg: `还差 ${gap} 秒，点击下方任一按钮自动对齐。`,
      mode: "normal"
    };
  }
  const over = sum - audio;
  return {
    kind: "warn", badge: `多出 ${over} 秒`,
    title: `分镜合计 ${proFmt(sum)}，${approx} ${proFmt(audio)}`,
    msg: `多出 ${over} 秒，点击下方任一按钮自动对齐。`,
    mode: "normal"
  };
}

function proRenderStatus() {
  const card = $("proFitCard");
  if (!card) return;
  const st = proStatus();
  const audio = Math.round(Number(MIX.audioSec) || 0);
  const sum = proSum();
  card.classList.remove("warn", "ok", "error");
  if (st.kind === "warn" || st.kind === "ok" || st.kind === "error") card.classList.add(st.kind);
  $("proFitBadge").textContent = st.badge;
  $("proFitTitle").textContent = st.title;
  $("proAudioLen").innerHTML = audio
    ? `${proFmt(audio)} <small>${audio} 秒${MIX.audioApprox ? " · 约" : ""}</small>`
    : "--";
  $("proSumLen").innerHTML = `${proFmt(sum)} <small>${sum} 秒</small>`;
  const diff = audio ? sum - audio : 0;
  $("proDiffLen").innerHTML = audio
    ? (diff === 0 ? `00:00 <small>正好</small>` : `${proFmt(Math.abs(diff))} <small>${diff > 0 ? "多" : "差"} ${Math.abs(diff)} 秒</small>`)
    : "--";
  $("proFitMsg").textContent = st.msg;
  const visible = !!audio && st.mode !== "ok" && st.mode !== "wait";
  const disabled = !audio || st.mode === "disabled" || st.mode === "wait";
  [["proAvgFitBtn", "平均时长"], ["proEndFitBtn", "末端对齐"]].forEach(([id, label]) => {
    const b = $(id);
    if (!b) return;
    b.textContent = label;
    b.disabled = disabled;
    b.classList.remove("hidden");
  });
  const tip = $("proFitTip");
  if (tip) tip.classList.toggle("hidden", !visible);
}

function proTakeFitSnapshot() {
  return { count: MIX.proCount, items: MIX.pro.map((g) => ({ ...g })) };
}

function proGrowForFit(need) {
  if (need <= MIX.proCount) return false;
  const last = MIX.pro[MIX.proCount - 1] || { source: "folder", dir: "", file: "", sec: 5, mirror: false, keepOriginal: false };
  const baseSec = Math.max(1, Math.min(120, Math.round(Number(last.sec) || 5)));
  for (let i = MIX.proCount; i < need; i++) {
    MIX.pro[i] = { ...last, sec: baseSec };
  }
  MIX.proCount = need;
  if ($("proGroupCount")) $("proGroupCount").value = String(need);
  return true;
}

function proPrepareFit() {
  const audio = Math.round(Number(MIX.audioSec) || 0);
  const st = proStatus();
  if (!audio || !["normal", "resize"].includes(st.mode)) return null;
  const snapshot = proTakeFitSnapshot();
  const grew = st.mode === "resize" && st.need ? proGrowForFit(st.need) : false;
  return { audio, st, snapshot, grew };
}

function proChangedList(before, targets) {
  const changed = [];
  targets.forEach((sec, i) => {
    const old = Math.round(Number(before.items[i] && before.items[i].sec) || 0);
    if (old !== sec) changed.push({ i, old, sec });
  });
  return changed;
}

function proCommitDurations(prep, targets, note) {
  const changed = proChangedList(prep.snapshot, targets);
  targets.forEach((sec, i) => { MIX.pro[i].sec = sec; });
  MIX.proUndo = prep.snapshot;
  MIX.proFitNote = note(changed, targets);
  buildProGroups();
  mixDiffCheck();
}

function proApplyAverage() {
  const prep = proPrepareFit();
  if (!prep) return;
  const n = MIX.proCount;
  const base = Math.floor(prep.audio / n);
  const rem = prep.audio - base * n;
  const targets = Array.from({ length: n }, (_, i) => base + (i >= n - rem ? 1 : 0));
  const prefix = prep.grew
    ? `为装下音频，已先增至 ${n} 个分镜（新增分镜沿用第 ${prep.snapshot.count} 个分镜素材）。`
    : "";
  proCommitDurations(prep, targets, () => `${prefix}已平均为 ${n} 个分镜：${targets.join("/")} 秒，合计 ${prep.audio} 秒。`);
  toast("已平均时长");
}

function proApplyEnd() {
  const prep = proPrepareFit();
  if (!prep) return;
  const n = MIX.proCount;
  const targets = proGroups().map((g) => Math.max(1, Math.min(120, Math.round(Number(g.sec) || 0))));
  let sumFirst = targets.slice(0, n - 1).reduce((a, b) => a + b, 0);
  let last = prep.audio - sumFirst;
  let hitHigh = false;
  let hitLow = false;
  if (last > 120) {
    hitHigh = true;
    targets[n - 1] = 120;
    let add = last - 120;
    for (let i = n - 2; i >= 0 && add > 0; i--) {
      const d = Math.min(add, 120 - targets[i]);
      targets[i] += d;
      add -= d;
    }
    if (add > 0) { toast("当前分镜数无法按末端对齐，请增加分镜数", true); return; }
  } else if (last < 1) {
    hitLow = true;
    targets[n - 1] = 1;
    let cut = sumFirst + 1 - prep.audio;
    for (let i = n - 2; i >= 0 && cut > 0; i--) {
      const d = Math.min(cut, targets[i] - 1);
      targets[i] -= d;
      cut -= d;
    }
    if (cut > 0) { toast("音频太短，无法按末端对齐", true); return; }
  } else {
    targets[n - 1] = last;
  }
  const prefix = prep.grew
    ? `为装下音频，已先增至 ${n} 个分镜（新增分镜沿用第 ${prep.snapshot.count} 个分镜素材）。`
    : "";
  proCommitDurations(prep, targets, (changed, finalTargets) => {
    let msg = prefix;
    if (!changed.length) {
      msg += "时长本来就已经对齐，没有改动。";
    } else if (changed.length === 1) {
      const c = changed[0];
      msg += `只调整${proSegLabel(c.i)}：${c.old}→${c.sec} 秒。`;
    } else {
      const show = changed.slice(0, 3).map((c) => `${proSegLabel(c.i)} ${c.old}→${c.sec} 秒`);
      msg += `已从末端调整 ${changed.length} 个分镜：${show.join("、")}${changed.length > 3 ? ` 等 ${changed.length} 个分镜` : ""}。`;
    }
    if (hitHigh) msg += "最后一个分镜已到 120 秒，继续向前补。";
    if (hitLow) msg += "最后一个分镜已到 1 秒，继续向前缩。";
    if (changed.length >= 3 || finalTargets.some((s) => s <= 2)) {
      msg += "末端分布改动较大，想更均匀可直接再点平均时长。";
    }
    msg += `合计 ${prep.audio} 秒。`;
    return msg;
  });
  toast("已按末端对齐");
}


function proSetCount(raw) {
  const n = Math.max(3, Math.min(20, Math.round(Number(raw) || 3)));
  if (n === MIX.proCount) { if ($("proGroupCount")) $("proGroupCount").value = String(n); return; }
  MIX.proCount = n;
  MIX.proUndo = null;
  MIX.proFitNote = "";
  if ($("proGroupCount")) $("proGroupCount").value = String(n);
  buildProGroups();
  mixDiffCheck();
}

function mixDiffCheck() {
  const box = $("mixDiffHint");
  if (MIX.seg === "pro") {
    if (box) box.hidden = true;
    proRenderStatus();
    return;
  }
  if (!box) return;
  const audioSec = MIX.audioSec || 0;
  if (!audioSec) { box.hidden = true; return; }
  box.hidden = false;
  $("mixDiffTitle").textContent = "时长说明";
  const tailAuto = "尾部将自动从素材文件夹随机抽取填满剩余时长";
  $("mixDiffText").textContent = `配音长度约 ${audioSec} 秒。${tailAuto}；素材不足时会自动续抽，个别超长素材会自动裁剪对齐。`;
}

function proEsc(v) {
  return String(v || "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

function buildProGroups() {
  const wrap = $("proGroups");
  if (!wrap) return;
  if (MIX.pro[0]) MIX.pro[0].mirror = false;
  const labels = Array.from({ length: 20 }, (_, i) => proSegLabel(i));
  let html = "";
  proGroups().forEach((g, i) => {
    const isFile = g.source === "file";
    html += `<div class="pro-group" data-g="${i}">
      <div class="pro-group-title">${labels[i]}</div>
      <div class="pro-source-tabs">
        <label><input type="radio" name="proSource${i}" class="pro-source" data-i="${i}" value="folder"${isFile ? "" : " checked"}><span>选择素材文件夹</span></label>
        <label><input type="radio" name="proSource${i}" class="pro-source" data-i="${i}" value="file"${isFile ? " checked" : ""}><span>选择一个视频</span></label>
      </div>
      <div class="pro-source-row pro-dir-row${isFile ? " hidden" : ""}">
        <button type="button" class="btn small secondary pro-dir" data-i="${i}"><svg><use href="#i-folder"/></svg>选择素材文件夹</button>
        <span class="path-show" id="proDir${i}">${g.dir ? proEsc(g.dir) : "未选择"}</span>
      </div>
      <div class="pro-source-row pro-file-row${isFile ? "" : " hidden"}">
        <input id="proFile${i}" class="input" placeholder="视频文件完整路径，如 D:\\素材\\开场.mp4" value="${proEsc(g.file)}">
        <button type="button" class="btn small secondary pro-file" data-i="${i}"><svg><use href="#i-folder"/></svg>选择一个视频</button>
      </div>
      <div class="pro-dur-row">
        <span>选择分镜时长</span>
        <input type="range" class="pro-range" data-i="${i}" min="1" max="120" step="1" value="${Math.max(1, Math.min(120, Number(g.sec) || 1))}">
        <input type="number" class="input pro-dur-num" data-i="${i}" min="1" max="120" step="1" value="${Math.max(1, Math.min(120, Number(g.sec) || 1))}">
        <span class="pro-dur-unit">秒</span>
      </div>
      <div class="pro-origin-box">
        <label class="chk pro-origin"><input type="checkbox" class="pro-origin-chk" data-i="${i}"${g.keepOriginal ? " checked" : ""}><span>保留素材原声</span></label>
        <div class="pro-origin-hint-line">勾选则保留视频素材原声，如实拍场景、已剪好的成片</div>
      </div>
    </div>`;
  });
  wrap.innerHTML = html;

  wrap.querySelectorAll(".pro-source").forEach((r) => r.addEventListener("change", (e) => {
    const i = Number(e.target.dataset.i);
    MIX.pro[i].source = e.target.value;
    MIX.proUndo = null;
    MIX.proFitNote = "";
    const card = e.target.closest(".pro-group");
    card.querySelector(".pro-dir-row").classList.toggle("hidden", e.target.value !== "folder");
    card.querySelector(".pro-file-row").classList.toggle("hidden", e.target.value !== "file");
    mixDiffCheck();
  }));

  wrap.querySelectorAll(".pro-range").forEach((r) => r.addEventListener("input", (e) => {
    const i = Number(e.target.dataset.i);
    const v = Math.max(1, Math.min(120, Math.round(Number(e.target.value) || 1)));
    MIX.pro[i].sec = v;
    const num = wrap.querySelector(`.pro-dur-num[data-i="${i}"]`);
    if (num) num.value = String(v);
    MIX.proUndo = null;
    MIX.proFitNote = "";
    mixDiffCheck();
  }));

  wrap.querySelectorAll(".pro-dur-num").forEach((n) => n.addEventListener("change", (e) => {
    const i = Number(e.target.dataset.i);
    const v = Math.max(1, Math.min(120, Math.round(Number(e.target.value) || 1)));
    MIX.pro[i].sec = v;
    e.target.value = String(v);
    const range = wrap.querySelector(`.pro-range[data-i="${i}"]`);
    if (range) range.value = String(v);
    MIX.proUndo = null;
    MIX.proFitNote = "";
    mixDiffCheck();
  }));

  wrap.querySelectorAll(".pro-dir").forEach((b) => b.addEventListener("click", async () => {
    const i = Number(b.dataset.i);
    const dir = await pickDir();
    if (dir) {
      MIX.pro[i].dir = dir;
      $(`proDir${i}`).textContent = dir;
      MIX.proUndo = null;
      MIX.proFitNote = "";
      if (i === 0) { ensureCoverBox(); loadCoverCandidates(); }
      mixDiffCheck();
    }
  }));

  wrap.querySelectorAll(".pro-file").forEach((b) => b.addEventListener("click", async () => {
    const i = Number(b.dataset.i);
    const f = await pickFile("视频文件 (*.mp4;*.mov;*.avi;*.mkv;*.wmv)", "所有文件 (*.*)");
    if (f) {
      MIX.pro[i].file = f;
      $(`proFile${i}`).value = f;
      MIX.proUndo = null;
      MIX.proFitNote = "";
      if (i === 0) { ensureCoverBox(); loadCoverCandidates(); }
      mixDiffCheck();
    }
  }));

  wrap.querySelectorAll(".pro-file-row input").forEach((inp) => inp.addEventListener("change", (e) => {
    const i = Number(e.target.closest(".pro-group").dataset.g);
    MIX.pro[i].file = e.target.value.trim();
    MIX.proUndo = null;
    MIX.proFitNote = "";
    if (i === 0) { ensureCoverBox(); loadCoverCandidates(); }
    mixDiffCheck();
  }));


  wrap.querySelectorAll(".pro-origin-chk").forEach((cb) => cb.addEventListener("change", (e) => {
    const i = Number(e.target.dataset.i);
    MIX.pro[i].keepOriginal = e.target.checked;
  }));

  if ($("proGroupCount")) $("proGroupCount").value = String(MIX.proCount);
  if ($("proCountMinus")) $("proCountMinus").disabled = MIX.proCount <= 3;
  if ($("proCountPlus")) $("proCountPlus").disabled = MIX.proCount >= 20;
}


async function pickDir() {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.choose_dir) {
    try { return await window.pywebview.api.choose_dir() || ""; } catch (e) { return ""; }
  }
  toast("桌面版支持文件夹选择；浏览器模式请手动填写路径", true);
  return "";
}

async function pickFile(ft1, ft2) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.choose_file) {
    try {
      const r = await window.pywebview.api.choose_file([ft1, ft2]);
      return r || "";
    } catch (e) { return ""; }
  }
  toast("桌面版支持文件选择；浏览器模式请手动填写路径", true);
  return "";
}

async function loadMixCovers() {
  try {
    const [d, ld, bd] = await Promise.all([
      api("/api/mix/covers"),
      api("/api/mix/layered-covers").catch(() => ({ covers: [] })),
      api("/api/mix/backgrounds").catch(() => ({ backgrounds: [] })),
    ]);
    MIX.layeredCovers = (ld && ld.covers) || [];
    MIX.coverBgList = (bd && bd.backgrounds) || [];
    MIX.covers = [...MIX.layeredCovers, ...((d && d.covers) || [])];
    const mc0 = $("mixCoverCount"); if (mc0) mc0.textContent = MIX.covers.length;
    mixRenderCoverGrid();
    mixRenderBgGrid();
  } catch (e) {}
}

function mixRenderCoverGrid() {
  const grid = $("mixCoverGrid");
  if (!grid) return;
  const list = MIX.coverUpload
    ? [{ file: "custom", name: "自定义底图", preset_title: "自定义底图", ratio: MIX.coverRatio }].concat(MIX.covers)
    : MIX.covers;
  const cat = MIX.coverCat || "all";
  const ratio = MIX.coverRatio || "9:16";
  const filtered = list.filter((c) => {
    if (c.file === "custom") return true;
    if ((c.ratio || "9:16") !== ratio) return false;
    if (cat === "all") return true;
    if (c.layered) return (c.cat || "") === cat;
    const base = (c.name || "").replace(/^h_/, "");
    return base.startsWith(cat);
  });
  // 分层模板优先；普通模板按自然顺序
  const natural = (s) => { const m = String(s).match(/^(\D+)(\d+)$/); return m ? [m[1], Number(m[2])] : [String(s), 0]; };
  const catOrder = { "懒人封面": 0, "饮食": 1, "情感": 2, "知识": 3, "科技": 4, "vlog": 5 };
  filtered.sort((a, b) => {
    if (!!a.layered !== !!b.layered) return a.layered ? -1 : 1;
    const ca = catOrder[a.cat || natural((a.name || "").replace(/^h_/, ""))[0]] ?? 9;
    const cb = catOrder[b.cat || natural((b.name || "").replace(/^h_/, ""))[0]] ?? 9;
    if (ca !== cb) return ca - cb;
    const na = natural((a.name || "").replace(/^h_/, ""));
    const nb = natural((b.name || "").replace(/^h_/, ""));
    return na[1] - nb[1] || String(a.name || "").localeCompare(String(b.name || ""));
  });
  let html = "";
  filtered.forEach((c) => {
    const active = (MIX.coverUpload && c.file === "custom") || MIX.coverTemplate === c.file || (c.layered && MIX.coverLayerTpl === c.id) ? "active" : "";
    const isLayered = !!c.layered;
    const imgSrc = c.file === "custom" ? "" : (c.preview ? (c.preview.startsWith("/") ? c.preview : "/" + c.preview) : "/" + c.file);
    const info = c.preset_title ? esc(c.preset_title) : esc(c.name);
    html += `<div class="cover-item ${active} ${isLayered ? "layered-cover is-" + (c.ratio === "9:16" ? "916" : "169") : ""}" data-file="${esc(c.file)}" data-id="${esc(c.id || "")}" data-layered="${isLayered ? "1" : "0"}" data-name="${esc(c.name || "")}" title="${info}">
      ${imgSrc ? `<img src="${imgSrc}" alt="${esc(c.name)}" loading="lazy">` : `<div class="cover-item-ph">自定义底图</div>`}
    </div>`;
  });
  grid.innerHTML = html || `<div class="help">该分类暂无模板。</div>`;
  const count = $("mixCoverCount");
  if (count) count.textContent = filtered.filter((c) => c.file !== "custom").length;
  grid.querySelectorAll(".cover-item").forEach((el) => el.addEventListener("click", () => {
    grid.querySelectorAll(".cover-item").forEach((x) => x.classList.remove("active"));
    el.classList.add("active");
    const c = MIX.covers.find((x) => (el.dataset.layered === "1" ? x.id === el.dataset.id : x.file === el.dataset.file));
    if (el.dataset.file === "custom") {
      MIX.coverTemplate = "";
      MIX.coverStyle = "";
      MIX.coverLayered = false;
      MIX.coverLayers = [];
      MIX.coverLayerTpl = "";
      MIX.coverTitleOverlay = "";
      MIX.coverBg = "";
    } else if (el.dataset.layered === "1" && c) {
      mixApplyLayeredTemplate(c);
      return;
    } else {
      const keepFrame = !!(MIX.coverBaseFrame && MIX.coverVideo && (MIX.coverFrames || []).length);
      MIX.coverTemplate = el.dataset.file;
      MIX.coverStyle = el.dataset.name || "";
      MIX.coverLayered = false;
      MIX.coverLayers = [];
      MIX.coverLayerTpl = "";
      MIX.coverTitleOverlay = "";
      MIX.coverBg = "";
      // 已手动选帧：换模板只换文字样式，底图不动；未选帧才用模板自带底图
      MIX.coverSrcMode = keepFrame ? "video" : "template";
      // 模板带预设标题 → 自动填入标题输入框（可再修改）
      const preset = MIX.covers.find((x) => x.file === MIX.coverTemplate);
      if (preset && preset.preset_title) {
        MIX.coverTitle = preset.preset_title;
        $("mixCoverTitle").value = preset.preset_title;
      }
    }
    mixCoverRefresh();
  }));
}

/* ---------- 分层模板：套用 / 底图库 / 图层渲染 ---------- */
function mixClone(obj) { return JSON.parse(JSON.stringify(obj || [])); }

function mixNormalizeLayers(list, prefix) {
  return mixClone(list || []).map((layer, i) => {
    if (!layer.id) layer.id = (prefix || "ly") + "_l" + i;
    return layer;
  });
}

function mixLayerRoleText(role) {
  const layer = (MIX.coverLayers || []).find((l) => l.role === role && l.type === "text");
  return layer ? (layer.text || "") : "";
}

function mixSetLayerTextByRole(role, text) {
  const layer = (MIX.coverLayers || []).find((l) => l.role === role && l.type === "text");
  if (!layer) return;
  layer.text = text;
  const el = $("mixLayerCanvas") && $("mixLayerCanvas").querySelector(`[data-id="${layer.id}"]`);
  if (el) el.textContent = text;
}

// 懒人封面模板差异已直接写在模板缩略图与标题占位文案里，无需额外提示条

function mixApplyLayeredTemplate(c) {
  const keepFrame = !!(MIX.coverBaseFrame && MIX.coverVideo && (MIX.coverFrames || []).length);
  MIX.coverLayered = true;
  MIX.coverLayerTpl = c.id || "";
  MIX.coverTemplate = "";
  MIX.coverStyle = "";
  MIX.coverUpload = "";
  // 已经手动选过帧：套用/切换分层模板只换文字图层，底图继续保持用户选中的帧
  MIX.coverBg = keepFrame ? "" : (c.bg || "");
  MIX.coverSrcMode = keepFrame ? "video" : "layered";
  MIX.coverLayers = mixNormalizeLayers(c.layers || [], c.id || "layered");
  MIX.coverTitleOverlay = (c.title_overlay || "").toLowerCase();
  MIX.coverBgOpts = { zoom: 1, x: 0, y: 0, brightness: 1 };
  MIX.coverStickers = [];
  MIX.coverTextOpts = null;
  MIX.coverTitle = mixLayerRoleText("title") || c.preset_title || "";
  MIX.coverSubtitle2 = mixLayerRoleText("sub");
  MIX.coverSubtitle = mixLayerRoleText("sub2");
  if ($("mixCoverTitle")) $("mixCoverTitle").value = MIX.coverTitle;
  if ($("mixCoverSubtitle2")) $("mixCoverSubtitle2").value = MIX.coverSubtitle2;
  if ($("mixCoverSubtitle")) $("mixCoverSubtitle").value = MIX.coverSubtitle;
  const first = (MIX.coverLayers || []).find((l) => l.type === "text" || l.type === "tag");
  MIX.coverLayerSelId = first ? first.id : "";
  mixRenderCoverGrid();
  mixRenderLayeredCanvas();
  mixRenderLayerList();
  if (first) mixSetActiveLayer(first.id);
  mixBgOptsSync();
  mixCoverRefresh();
  toast("已套用分层模板：" + (c.name || c.preset_title || ""));
}

function mixRenderBgGrid() {
  const grid = $("mixBgGrid");
  if (!grid) return;
  const cat = MIX.coverBgCat || "all";
  const ratio = MIX.coverRatio || "9:16";
  const items = (MIX.coverBgList || []).filter((b) => (b.ratio || "9:16") === ratio && (cat === "all" || b.cat === cat));
  if (!items.length) {
    grid.innerHTML = `<div class="help">当前分类/比例暂无底图；可直接点「上传自定义底图」。</div>`;
    return;
  }
  grid.innerHTML = items.map((b) => `
    <div class="cover-item ${MIX.coverBg === b.file ? "active" : ""} ${(b.ratio || "9:16") === "16:9" ? "is-169" : "is-916"}" data-file="${esc(b.file)}" title="${esc(b.name)}">
      <img src="/${esc(b.file)}" alt="${esc(b.name)}" loading="lazy">
      <span class="cover-name">${esc(b.name)}</span>
    </div>`).join("");
  grid.querySelectorAll(".cover-item").forEach((el) => el.addEventListener("click", () => {
    grid.querySelectorAll(".cover-item").forEach((x) => x.classList.remove("active"));
    el.classList.add("active");
    MIX.coverBg = el.dataset.file;
    MIX.coverBgOpts = { zoom: 1, x: 0, y: 0, brightness: 1 };
    MIX.coverTemplate = "";
    MIX.coverStyle = "";
    MIX.coverBaseFrame = false;
    MIX.coverSrcMode = "layered";
    mixBgOptsSync();
    mixCoverRefresh();
    toast("已换底图，文字/标签/装饰层保留");
  }));
}

function mixApplyBgPreviewStyle() {
  const img = $("mixCoverPrevImg");
  if (!img) return;
  const o = MIX.coverBgOpts || {};
  if (!MIX.coverLayered) {
    img.style.transform = "";
    img.style.filter = "";
    return;
  }
  const zoom = Math.max(1, Math.min(2, Number(o.zoom) || 1));
  const x = Math.max(-0.5, Math.min(0.5, Number(o.x) || 0));
  const y = Math.max(-0.5, Math.min(0.5, Number(o.y) || 0));
  const bright = Math.max(0.3, Math.min(1.4, Number(o.brightness) || 1));
  img.style.transformOrigin = "center center";
  img.style.transform = `translate(${(-x * 100).toFixed(1)}%, ${(-y * 100).toFixed(1)}%) scale(${zoom.toFixed(3)})`;
  img.style.filter = `brightness(${bright.toFixed(3)})`;
}

function mixBgOptsSync() {
  const o = MIX.coverBgOpts || {};
  const set = (id, val) => { const el = $(id); if (el) el.value = String(val); };
  set("mixBgZoom", Number(o.zoom) || 1);
  set("mixBgX", Number(o.x) || 0);
  set("mixBgY", Number(o.y) || 0);
  set("mixBgBright", Number(o.brightness) || 1);
  if ($("mixBgZoomVal")) $("mixBgZoomVal").textContent = (Number(o.zoom) || 1).toFixed(2) + "×";
  if ($("mixBgXVal")) $("mixBgXVal").textContent = (Number(o.x) || 0).toFixed(2);
  if ($("mixBgYVal")) $("mixBgYVal").textContent = (Number(o.y) || 0).toFixed(2);
  if ($("mixBgBrightVal")) $("mixBgBrightVal").textContent = (Number(o.brightness) || 1).toFixed(2);
  mixApplyBgPreviewStyle();
}

function mixBgOptsRead() {
  MIX.coverBgOpts = {
    zoom: Math.max(1, Math.min(2, Number(($("mixBgZoom") || {}).value || 1))),
    x: Math.max(-0.5, Math.min(0.5, Number(($("mixBgX") || {}).value || 0))),
    y: Math.max(-0.5, Math.min(0.5, Number(($("mixBgY") || {}).value || 0))),
    brightness: Math.max(0.3, Math.min(1.4, Number(($("mixBgBright") || {}).value || 1))),
  };
  mixBgOptsSync();
  mixRenderLayeredCanvas();
}

function mixDuplicateSelectedLayer() {
  if (!MIX.coverLayered || !MIX.coverLayerSelId) { toast("先选中一个图层", true); return; }
  const i = MIX.coverLayers.findIndex((l) => l.id === MIX.coverLayerSelId);
  if (i < 0) return;
  const cp = mixClone(MIX.coverLayers[i]);
  cp.id = "l_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 5);
  cp.x = Math.min(0.94, (Number(cp.x) || 0) + 0.025);
  cp.y = Math.min(0.94, (Number(cp.y) || 0) + 0.025);
  MIX.coverLayers.splice(i + 1, 0, cp);
  MIX.coverLayerSelId = cp.id;
  mixRenderLayeredCanvas();
  mixRenderLayerList();
  mixSetActiveLayer(cp.id);
  toast("已复制当前图层");
}

function mixMoveSelectedLayer(dir) {
  if (!MIX.coverLayered || !MIX.coverLayerSelId) { toast("先选中一个图层", true); return; }
  const i = MIX.coverLayers.findIndex((l) => l.id === MIX.coverLayerSelId);
  const j = i + (dir < 0 ? -1 : 1);
  if (i < 0 || j < 0 || j >= MIX.coverLayers.length) return;
  const tmp = MIX.coverLayers[i];
  MIX.coverLayers[i] = MIX.coverLayers[j];
  MIX.coverLayers[j] = tmp;
  mixRenderLayeredCanvas();
  mixRenderLayerList();
  mixSetActiveLayer(MIX.coverLayerSelId);
}

function mixLayerTypeName(layer) {
  const t = (layer.type || "text").toLowerCase();
  if (t === "tag" || t === "label") return "标签";
  if (t === "shape") return layer.shape === "line" ? "线条" : "色块";
  if (t === "sticker" || t === "emoji") return "贴纸";
  return "文字";
}

function mixRenderLayerList() {
  const box = $("mixLayerList");
  if (!box) return;
  if (!MIX.coverLayered || !(MIX.coverLayers || []).length) {
    box.innerHTML = `<span class="help">当前不是分层模板；在「模板」里选带「分层」标记的模板后可逐层编辑。</span>`;
    return;
  }
  box.innerHTML = MIX.coverLayers.map((layer, i) => {
    const name = mixLayerTypeName(layer);
    const txt = String(layer.text || "").replace(/\n/g, " ") || (name === "色块" ? "矩形色块" : name === "线条" ? "装饰线条" : "空图层");
    return `<div class="ce-layer-row ${MIX.coverLayerSelId === layer.id ? "active" : ""}" data-id="${esc(layer.id)}">
      <span class="ly-type">${name}</span>
      <span class="ly-text">${esc(txt)}</span>
      <button class="ly-btn" data-act="toggle" title="${layer.visible === false ? "显示" : "隐藏"}">${layer.visible === false ? "○" : "●"}</button>
      <button class="ly-btn danger" data-act="del" title="删除这一层">×</button>
    </div>`;
  }).join("");
  box.querySelectorAll(".ce-layer-row").forEach((row) => {
    const id = row.dataset.id;
    row.addEventListener("click", (ev) => {
      const act = ev.target.closest(".ly-btn");
      if (act) {
        ev.stopPropagation();
        const layer = MIX.coverLayers.find((l) => l.id === id);
        if (!layer) return;
        if (act.dataset.act === "toggle") {
          layer.visible = layer.visible === false;
          mixRenderLayeredCanvas();
          mixRenderLayerList();
        } else if (act.dataset.act === "del") {
          mixDeleteLayerById(id);
        }
        return;
      }
      mixSetActiveLayer(id);
    });
  });
}

function mixDeleteLayerById(id) {
  MIX.coverLayers = (MIX.coverLayers || []).filter((l) => l.id !== id);
  if (MIX.coverLayerSelId === id) MIX.coverLayerSelId = "";
  mixRenderLayeredCanvas();
  mixRenderLayerList();
  mixCoverRefresh();
}

function mixDeleteActiveTextLayer() {
  const el = document.querySelector(".ce-txt-layer.ce-txt-active");
  if (!el) return false;
  const role = el.dataset.role || "";
  el.classList.remove("ce-txt-active");
  el.classList.add("hidden");
  el.textContent = "";
  if (MIX.coverTextOpts && MIX.coverTextOpts[role]) delete MIX.coverTextOpts[role];
  if (role === "title") MIX.coverTitle = "";
  else if (role === "sub") MIX.coverSubtitle2 = "";
  else if (role === "sub2") MIX.coverSubtitle = "";
  else if (role === "subtitle") {
    MIX.subtitle = false;
    if ($("mixSubtitleSwitch")) $("mixSubtitleSwitch").checked = false;
  }
  const meta = (typeof CE_ROLE_META !== "undefined") ? CE_ROLE_META[role] : null;
  const input = meta && meta.inputEl ? meta.inputEl() : null;
  if (input) input.value = "";
  MIX.coverActiveRole = "";
  mixCoverTextOverlay();
  return true;
}

function mixSetActiveLayer(id) {
  // 选中图层时把侧栏输入框/旧编辑焦点释放掉，确保后续 Delete 键落到图层快捷键上
  const ae = document.activeElement;
  if (ae && (ae.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(ae.tagName))) {
    const canvas = $("mixLayerCanvas");
    if (!canvas || !canvas.contains(ae)) { try { ae.blur(); } catch (_) {} }
  }
  MIX.coverLayerSelId = id || "";
  const canvas = $("mixLayerCanvas");
  if (canvas) {
    canvas.querySelectorAll(".ce-layer").forEach((el) => el.classList.toggle("selected", el.dataset.id === id));
  }
  const box = $("mixLayerList");
  if (box) box.querySelectorAll(".ce-layer-row").forEach((row) => row.classList.toggle("active", row.dataset.id === id));
  mixSyncLayeredStyleBar();
}

function mixSyncLayeredStyleBar() {
  const layer = (MIX.coverLayers || []).find((l) => l.id === MIX.coverLayerSelId) || {};
  if (!layer) return;
  const fam = layer.font || "";
  const sz = layer.size != null ? String(layer.size) : "";
  if ($("mixFontFamily")) $("mixFontFamily").value = fam;
  if ($("mixFontSize")) {
    Array.from($("mixFontSize").options).filter((o) => o.dataset && o.dataset.temp === "1").forEach((o) => o.remove());
    const opt = Array.from($("mixFontSize").options).find((o) => o.value && Math.abs(Number(o.value) - Number(sz)) < 0.012);
    if (opt) $("mixFontSize").value = opt.value;
    else if (sz !== "" && !isNaN(Number(sz))) {
      const o = document.createElement("option");
      o.value = sz; o.textContent = "自定义 " + (Number(sz) * 100).toFixed(1);
      o.dataset.temp = "1";
      $("mixFontSize").appendChild(o);
      $("mixFontSize").value = sz;
    } else $("mixFontSize").value = "";
  }
  if ($("mixFontColor")) $("mixFontColor").value = layer.color || "#ffffff";
  if ($("mixFontStroke")) $("mixFontStroke").value = layer.stroke != null ? String(layer.stroke) : "";
  if ($("mixFontBold")) $("mixFontBold").checked = layer.bold !== false;
  if ($("mixLayerScale")) $("mixLayerScale").value = String(Math.round((Number(layer.scale) || 1) * 100));
  if ($("mixLayerScaleVal")) $("mixLayerScaleVal").textContent = Math.round((Number(layer.scale) || 1) * 100) + "%";
}

function mixApplyLayeredStyleBar() {
  if (!MIX.coverLayered || !MIX.coverLayerSelId) return;
  const layer = (MIX.coverLayers || []).find((l) => l.id === MIX.coverLayerSelId);
  if (!layer) return;
  const fam = $("mixFontFamily") && $("mixFontFamily").value;
  if (fam) layer.font = fam;
  const sz = $("mixFontSize") && $("mixFontSize").value;
  if (sz !== "" && sz != null) {
    const v = Number(sz);
    if (!isNaN(v) && v >= 0.03 && v <= 0.35) layer.size = v;
  }
  const stk = $("mixFontStroke") && $("mixFontStroke").value;
  if (stk !== "") layer.stroke = Number(stk);
  if ($("mixFontBold")) layer.bold = $("mixFontBold").checked;
  if ($("mixFontColor")) layer.color = $("mixFontColor").value;
  mixRenderLayeredCanvas();
  mixRenderLayerList();
}

function mixAddLayeredLayer(kind) {
  if (!MIX.coverBg && !MIX.coverUpload && !MIX.coverVideo && !MIX.coverTemplate && !MIX.coverLayered) {
    toast("先选模板或底图，再添加图层", true);
    return;
  }
  if (!MIX.coverLayered) {
    MIX.coverLayered = true;
    MIX.coverLayers = [];
  }
  const id = "l_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 5);
  const base = { id: id, x: 0.08, y: 0.50, size: 0.06, color: "#ffffff", bold: true, font: "msyhbd", opacity: 1 };
  let layer;
  if (kind === "tag") layer = Object.assign(base, { type: "tag", text: "新标签", size: 0.04, color: "#111111", bg: "#FFD166", radius: 0.012, padding: 0.014, border: "", border_width: 0.0015 });
  else if (kind === "line") layer = Object.assign(base, { type: "shape", shape: "line", x: 0.08, y: 0.62, w: 0.20, h: 0.007, fill: "#FFD166", size: 0.02 });
  else if (kind === "rect") layer = Object.assign(base, { type: "shape", shape: "rect", x: 0.08, y: 0.66, w: 0.35, h: 0.12, fill: "#FFFFFF", opacity: 0.16, radius: 0.01 });
  else layer = Object.assign(base, { type: "text", text: "新文字", role: "extra", align: "left", max_w: 0.8, line_h: 1.2 });
  MIX.coverLayers.push(layer);
  MIX.coverLayerSelId = id;
  mixRenderLayeredCanvas();
  mixRenderLayerList();
  mixSetActiveLayer(id);
  const el = $("mixLayerCanvas") && $("mixLayerCanvas").querySelector(`[data-id="${id}"]`);
  if (el && (kind === "text" || kind === "tag")) requestAnimationFrame(() => el.focus());
}

function mixRenderLayeredCanvas() {
  const wrap = $("mixCoverBgWrap");
  const canvas = $("mixLayerCanvas");
  if (!wrap || !canvas) return;
  if (!MIX.coverLayered || !(MIX.coverLayers || []).length) {
    canvas.classList.add("hidden");
    canvas.innerHTML = "";
    wrap.classList.remove("layered-mode");
    return;
  }
  wrap.classList.add("layered-mode");
  canvas.classList.remove("hidden");
  canvas.innerHTML = "";
  const baseW = wrap.clientWidth || 264;
  const baseH = wrap.clientHeight || 470;
  const fontCss = (key) => ({
    msyh: '"Microsoft YaHei"', msyhbd: '"Microsoft YaHei"', simhei: '"SimHei"',
    simsun: '"SimSun"', simkai: '"KaiTi"', arialbd: 'Arial'
  })[key] || '"Microsoft YaHei"';
  const shadow = (layer) => {
    if (layer.shadow) return String(layer.shadow);
    return "none";
  };
  (MIX.coverLayers || []).forEach((layer) => {
    if (layer.visible === false) return;
    const sc = Math.max(0.5, Math.min(2, Number(layer.scale) || 1));
    const el = document.createElement("div");
    el.className = "ce-layer " + (layer.type === "tag" || layer.type === "label" ? "tag" : layer.type === "shape" ? "shape" : (layer.type === "sticker" || layer.type === "emoji") ? "sticker" : "text");
    el.dataset.id = layer.id;
    const x = Math.min(0.98, Math.max(0.0, Number(layer.x != null ? layer.x : 0.1)));
    const y = Math.min(0.98, Math.max(0.0, Number(layer.y != null ? layer.y : 0.5)));
    el.style.left = (x * 100).toFixed(2) + "%";
    el.style.top = (y * 100).toFixed(2) + "%";
    if (layer.type === "shape") {
      el.style.width = Math.max(1, Math.round((Number(layer.w) || 0.1) * baseW * sc)) + "px";
      el.style.height = Math.max(1, Math.round((Number(layer.h) || 0.01) * baseH * sc)) + "px";
      el.style.background = layer.fill || layer.color || "#fff";
      el.style.borderRadius = Math.round((Number(layer.radius) || 0) * baseW) + "px";
      el.style.opacity = layer.opacity != null ? String(layer.opacity) : "1";
    } else if (layer.type === "sticker" || layer.type === "emoji") {
      el.textContent = layer.text || layer.char || "⭐";
      el.style.fontSize = Math.max(14, Math.round((Number(layer.size) || 0.08) * baseW * sc)) + "px";
      el.style.lineHeight = "1";
    } else {
      el.textContent = layer.text || "";
      el.style.fontSize = Math.max(3, Math.round((Number(layer.size) || 0.06) * baseW * sc)) + "px";
      el.style.fontFamily = fontCss(layer.font || "msyhbd");
      el.style.fontWeight = layer.bold !== false ? "700" : "400";
      el.style.color = layer.color || "#fff";
      el.style.lineHeight = String(layer.line_h || 1.18);
      el.style.textAlign = layer.align || "left";
      el.style.opacity = layer.opacity != null ? String(layer.opacity) : "1";
      el.style.textShadow = shadow(layer);
      if (layer.type === "tag" || layer.type === "label") {
        const pad = Math.max(2, Math.round((Number(layer.padding) || 0.014) * baseW * sc));
        el.style.background = layer.bg || "#fff";
        el.style.borderRadius = Math.round((Number(layer.radius) || 0.012) * baseW * sc) + "px";
        el.style.padding = `${pad}px ${pad}px`;
        el.style.border = layer.border ? `${Math.max(1, Math.round((Number(layer.border_width) || 0.0015) * baseW * sc))}px solid ${layer.border}` : "0";
      } else {
        const stk = layer.stroke != null ? Number(layer.stroke) : 0;
        if (stk > 0) {
          const px = Math.max(1, Math.round(stk * baseW * sc));
          el.style.webkitTextStroke = `${px}px ${layer.stroke_color || "#000"}`;
          el.style.paintOrder = "stroke fill";
        }
        if ((layer.align || "left") === "center") el.style.transform = "translateX(-50%)";
        else if ((layer.align || "left") === "right") el.style.transform = "translateX(-100%)";
        const mw = Number(layer.max_w) || 0;
        el.style.maxWidth = mw > 0 ? Math.round(mw * 100) + "%" : "none";
        el.style.width = "max-content";
        el.style.whiteSpace = mw > 0 ? "pre-wrap" : "pre";
      }
      el.contentEditable = "plaintext-only";
      el.spellcheck = false;
      el.addEventListener("input", () => {
        layer.text = el.textContent;
        if (layer.role === "title") { MIX.coverTitle = layer.text; if ($("mixCoverTitle")) $("mixCoverTitle").value = layer.text; }
        if (layer.role === "sub") { MIX.coverSubtitle2 = layer.text; if ($("mixCoverSubtitle2")) $("mixCoverSubtitle2").value = layer.text; }
        if (layer.role === "sub2") { MIX.coverSubtitle = layer.text; if ($("mixCoverSubtitle")) $("mixCoverSubtitle").value = layer.text; }
        mixRenderLayerList();
      });
      el.addEventListener("keydown", (ev) => { if (ev.key === "Escape") el.blur(); });
    }
    // 选中 + 拖拽：单击只选中，双击进入编辑；选中后可直接拖动
    const editable = el.classList.contains("text") || el.classList.contains("tag");
    el.addEventListener("pointerdown", (ev) => {
      if (ev.button !== 0) return;
      ev.preventDefault();
      mixSetActiveLayer(layer.id);
      const wr = wrap.getBoundingClientRect();
      const r0 = el.getBoundingClientRect();
      const nearR = ev.clientX >= r0.right - 22;
      const handleMode = (nearR && ev.clientY <= r0.top + 26) ? "rotate"
        : (nearR && ev.clientY >= r0.bottom - 26) ? "scale" : "move";
      const ccx = r0.left + r0.width / 2, ccy = r0.top + r0.height / 2;
      const start = {
        x: ev.clientX, y: ev.clientY, ox: x, oy: y, w: wr.width, h: wr.height, moved: false,
        mode: handleMode,
        startScale: Math.max(0.5, Math.min(2, Number(layer.scale) || 1)),
        startRot: Number(layer.rot) || 0,
        cx: ccx, cy: ccy,
        a0: Math.atan2(ev.clientY - ccy, ev.clientX - ccx),
        d0: Math.hypot(ev.clientX - ccx, ev.clientY - ccy) || 1,
      };
      const onMove = (e) => {
        if (start.mode === "rotate") {
          const a = Math.atan2(e.clientY - start.cy, e.clientX - start.cx);
          let deg = Math.round(start.startRot + (a - start.a0) * 180 / Math.PI);
          while (deg > 180) deg -= 360;
          while (deg < -180) deg += 360;
          if (Math.abs(deg) < 4) deg = 0;
          layer.rot = deg;
          el.style.transform = `rotate(${deg}deg)`;
          return;
        }
        if (start.mode === "scale") {
          const d = Math.hypot(e.clientX - start.cx, e.clientY - start.cy) || 1;
          const sc = Math.max(0.5, Math.min(2, start.startScale * (d / start.d0)));
          layer.scale = Math.round(sc * 100) / 100;
          el.style.fontSize = Math.max(layer.type === "shape" ? 1 : 3, Math.round((Number(layer.size) || 0.06) * (wr.width || 264) * layer.scale)) + "px";
          return;
        }
        const dx = e.clientX - start.x, dy = e.clientY - start.y;
        if (!start.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
        start.moved = true;
        layer.x = Math.min(0.98, Math.max(0.0, start.ox + dx / Math.max(1, start.w)));
        layer.y = Math.min(0.98, Math.max(0.0, start.oy + dy / Math.max(1, start.h)));
        el.style.left = (layer.x * 100).toFixed(2) + "%";
        el.style.top = (layer.y * 100).toFixed(2) + "%";
      };
      const onUp = () => {
        document.removeEventListener("pointermove", onMove);
        document.removeEventListener("pointerup", onUp);
        mixRenderLayerList();
      };
      document.addEventListener("pointermove", onMove);
      document.addEventListener("pointerup", onUp);
    });
    if (editable) {
      el.addEventListener("dblclick", (ev) => {
        ev.preventDefault();
        el.focus();
        const sel = window.getSelection();
        if (sel) { const r = document.createRange(); r.selectNodeContents(el); sel.removeAllRanges(); sel.addRange(r); }
      });
    }
    if (MIX.coverLayerSelId === layer.id) el.classList.add("selected");
    const _lrot = Number(layer.rot) || 0;
    if (_lrot) el.style.transform = ((el.style.transform && el.style.transform !== "none") ? el.style.transform + " " : "") + `rotate(${_lrot}deg)`;
    if (el.classList.contains("sticker")) el.style.transformOrigin = "center center";
    canvas.appendChild(el);
  });
}


function ensureCoverBox() {
  // 选完头部/第一组素材后：封面默认生成（生成封面单选态），封面设计区自动展开
  MIX.useCover = true;
  MIX.coverMode = "generate";
  const gr = document.querySelector('input[name="mixCoverMode"][value="generate"]');
  if (gr) gr.checked = true;
  const box = $("mixCoverBox");
  if (box) box.classList.remove("hidden");
  const up = $("mixCoverUploadPanel");
  if (up) up.classList.add("hidden");
  // 已有素材目录但还没加载过选帧：自动补上一次，保证下次点帧就能出预览
  if (!MIX.coverVideo && !(MIX.coverFrames || []).length && firstCoverDir()) {
    loadCoverCandidates();
  }
  mixCoverRefresh();
}

function activateCoverVideoPanel() {
  // 选完头部文件夹/固定视频/第一组素材后：自动加载选帧时间轴（横条）
  MIX.coverSrcMode = "video";
  loadCoverCandidates();
}

let _cvTimer = null;
let _coverRefreshSeq = 0;

function firstCoverDir() {
  // 选帧候选视频的素材文件夹：懒人=头部文件夹（或固定头部视频所在目录）；高级=第一组已设置的素材
  if (MIX.seg === "pro") {
    const g = proGroups().find((x) => (x.source === "file" && x.file) || (x.source === "folder" && x.dir));
    if (!g) return "";
    if (g.source === "folder") return g.dir;
    return g.file.replace(/\\/g, "/").replace(/\/[^/]+$/, "");
  }
  if (MIX.headType === "fixed" && MIX.headFile) return MIX.headFile.replace(/\\/g, "/").replace(/\/[^/]+$/, "");
  return MIX.tailDir || "";
}

async function loadCoverCandidates() {
  // 自动确定选帧视频（固定=上方已选文件；随机/高级第一组=目录第一个视频），直接开始选帧
  const dir = firstCoverDir();
  const framesBox = $("mixFramesBig");
  const info = $("mixFrameInfo2");
  const _noVideo = (msg) => {
    if (framesBox) framesBox.innerHTML = '<span class="help">' + (msg || "尚未加载帧预览") + '</span>';
    if (info) info.textContent = "0.0s / 0.0s";
  };
  if (!dir) { _noVideo("未选素材文件夹，请先选头部/第一组文件夹"); return; }
  try {
    const d = await api("/api/mix/cover-candidates", {
      method: "POST",
      body: JSON.stringify({ dir }),
      headers: { "Content-Type": "application/json" },
    });
    MIX.coverCandidates = (d && d.videos) || [];
    if (!MIX.coverCandidates.length) { _noVideo("该文件夹无视频"); return; }
    let auto = MIX.coverCandidates[0].path;
    if (MIX.seg === "lazy" && MIX.headType === "fixed" && MIX.headFile) {
      const hit = MIX.coverCandidates.find((v) => v.path.replace(/\\/g, "/") === MIX.headFile.replace(/\\/g, "/"));
      if (hit) auto = hit.path;
    }
    setupCoverVideo(auto);
  } catch (e) { _noVideo("加载失败"); }
}

async function setupCoverVideo(path) {
  if (!path) return;
  MIX.coverVideo = path;
  MIX.coverBaseFrame = false;
  MIX.coverSrcMode = "video";
  const info = $("mixFrameInfo2");
  const framesBox = $("mixFramesBig");
  try {
    // B 站式帧预览横条：12 帧缩略图时间轴 + 时长
    const fd = await api("/api/mix/cover-frames", {
      method: "POST",
      body: JSON.stringify({ video: path, n: 12 }),
      headers: { "Content-Type": "application/json" },
    });
    MIX.coverFrames = (fd && fd.frames) || [];
    if (fd && fd.duration) {
      MIX.coverVideoDur = fd.duration;
      MIX.coverFrameT = 0;
      if (info) info.textContent = `0.0s / ${fd.duration.toFixed(1)}s`;
    }
    if (MIX.coverFrames.length) {
      framesBox.innerHTML = MIX.coverFrames.map((f, i) =>
        `<img class="ce-frame-thumb${i === 0 ? " on" : ""}" data-i="${i}" data-t="${f.t}" src="${f.url}" title="${f.t.toFixed(1)}s" style="width:92px;height:52px;object-fit:cover;border-radius:4px;cursor:pointer;flex:none;border:2px solid transparent" loading="lazy">`).join("");
    } else {
      framesBox.innerHTML = '<span class="help">帧预览生成失败（时长识别异常）</span>';
    }
    mixCoverRefresh();
  } catch (e) {}
}

function renderStickerPicks() {
  const box = $("mixStickerPicks");
  if (!box) return;
  if (!MIX.coverStickers.length) { box.innerHTML = '<span class="help">尚未添加</span>'; return; }
  box.innerHTML = MIX.coverStickers.map((s, i) =>
    `<button class="sticker-pick" data-i="${i}" title="点击移除">${s.char}<span class="x">×</span></button>`).join("");
  box.querySelectorAll(".sticker-pick").forEach((b) => b.addEventListener("click", () => {
    MIX.coverStickers.splice(Number(b.dataset.i), 1);
    renderStickerPicks();
    mixCoverStickerOverlay();
  }));
}

/* ---------- 封面预览：底图 + 三层可选中文字 overlay + 贴纸 overlay ---------- */
const CE_ROLES = ["title", "sub", "sub2", "subtitle"];
const CE_ROLE_META = {
  title: { input: () => MIX.coverTitle || "", inputEl: () => $("mixCoverTitle"), defSize: 0.057 },
  sub: { input: () => MIX.coverSubtitle2 || "", inputEl: () => $("mixCoverSubtitle2"), defSize: 0.024 },
  sub2: { input: () => MIX.coverSubtitle || "", inputEl: () => $("mixCoverSubtitle"), defSize: 0.015 },
  subtitle: { input: () => "此处为字幕显示位置，可修改字幕样式、大小与位置", inputEl: () => null, defSize: 0.07, fixed: true, defCx: 0.5, defCy: 0.80 },
};
// 字幕字号：工具条 size（相对宽）× 0.5 → 相对画面高，0.07 ≈ 1080p 下 38px
const CE_SUB_SIZE_FACTOR = 0.62;
const CE_FONT_CSS = { msyh: '"Microsoft YaHei"', simhei: '"SimHei"', simsun: '"SimSun"', simkai: '"KaiTi"', arialbd: '"Arial Black"' };
function ceLayer(role) { return document.querySelector(`.ce-txt-layer[data-role="${role}"]`); }
function mixApplyLayerStyles(role) {
  const el = ceLayer(role);
  if (!el) return;
  const meta = CE_ROLE_META[role];
  const opts = (MIX.coverTextOpts || {})[role] || {};
  const wrap = $("mixCoverBgWrap");
  const baseW = wrap && wrap.clientWidth ? wrap.clientWidth : 264;
  const baseH = wrap && wrap.clientHeight ? wrap.clientHeight : 400;
  if (role === "subtitle") {
    // 字幕层：字号按画面高度换算，位置用中心坐标（可任意拖动）
    const size = (opts.size != null ? Number(opts.size) : meta.defSize) * CE_SUB_SIZE_FACTOR;
    el.style.fontSize = Math.max(9, Math.round(size * baseH)) + "px";
    el.style.fontFamily = opts.font ? (CE_FONT_CSS[opts.font] || '"Microsoft YaHei"') : '"Microsoft YaHei"';
    el.style.fontWeight = opts.bold !== false ? "900" : "700";
    el.style.color = opts.color || "#ffffff";
    const stk = opts.stroke != null ? Number(opts.stroke) : 0.015;
    if (stk > 0) {
      const px = Math.max(1, Math.round(stk * 40));
      el.style.textShadow = `-${px}px 0 #000,${px}px 0 #000,0 -${px}px #000,0 ${px}px #000,-${px}px -${px}px #000,${px}px ${px}px #000,-${px}px ${px}px #000,${px}px -${px}px #000`;
    } else {
      el.style.textShadow = "none";
    }
    const cx = opts.cx != null ? Number(opts.cx) : meta.defCx;
    const cy = opts.cy != null ? Number(opts.cy) : meta.defCy;
    el.style.left = (cx * 100).toFixed(2) + "%";
    el.style.top = (cy * 100).toFixed(2) + "%";
    const _srot = Number(opts.rot) || 0;
    el.style.transform = "translate(-50%, -50%)" + (_srot ? ` rotate(${_srot}deg)` : "");
    el.style.maxWidth = "92%";
    return;
  }
  const ratio = MIX.coverRatio && MIX.coverRatio === "16:9" ? 1.8 : 1; // 横屏字相对更大
  const size = (opts.size != null ? Number(opts.size) : meta.defSize) * baseW * Math.min(1.15, 0.75 + 0.25 * ratio);
  el.style.fontSize = Math.max(11, Math.round(size)) + "px";
  el.style.fontFamily = opts.font ? (CE_FONT_CSS[opts.font] || '"Microsoft YaHei"') : '"Microsoft YaHei"';
  el.style.fontWeight = opts.bold !== false ? "900" : "700";
  el.style.color = opts.color || "#ffffff";
  if (opts.stroke != null && Number(opts.stroke) > 0) {
    const px = Math.max(1, Math.round(Number(opts.stroke) * baseW));
    el.style.textShadow = `0 0 2px #000,0 0 ${px * 2}px #000,-${px}px 0 ${px}px #000,${px}px 0 ${px}px #000,0 -${px}px ${px}px #000,0 ${px}px ${px}px #000`;
  } else {
    el.style.textShadow = "0 2px 6px rgba(0,0,0,.6)";
  }
  // 位置：可拖拽（x/y 百分比），未自定义时用 CSS 默认（居中，框围绕文字）
  if (opts.x != null) el.style.left = (Number(opts.x) * 100).toFixed(1) + "%";
  else el.style.left = "";
  if (opts.y != null) {
    el.style.top = (Number(opts.y) * 100).toFixed(1) + "%";
  } else if (role === "title") {
    const lines = (meta.input() || "").split("\n").length + Math.ceil((meta.input() || "").length / 8) - 1;
    el.style.top = lines > 1 ? "10%" : "12%";
  } else {
    el.style.top = role === "sub" ? "57%" : "61%";
  }
  const _rot = Number(opts.rot) || 0;
  const _tf = (opts.x != null ? "" : "translateX(-50%)") + (_rot ? ` rotate(${_rot}deg)` : "");
  el.style.transform = _tf.trim() || "none";
}
function mixCoverTextOverlay() {
  if (MIX.coverLayered) {
    CE_ROLES.forEach((role) => {
      const el = ceLayer(role);
      if (!el) return;
      if (role === "subtitle") {
        el.textContent = CE_ROLE_META.subtitle.input();
        el.classList.toggle("hidden", !MIX.subtitle);
        mixApplyLayerStyles(role);
        return;
      }
      el.classList.add("hidden");
    });
    return;
  }
  CE_ROLES.forEach((role) => {
    const el = ceLayer(role);
    if (!el) return;
    if (role === "subtitle") {
      el.textContent = CE_ROLE_META.subtitle.input();
      el.classList.toggle("hidden", !MIX.subtitle);
      mixApplyLayerStyles(role);
      return;
    }
    const txt = CE_ROLE_META[role].input();
    const opts = (MIX.coverTextOpts || {})[role] || {};
    el.textContent = txt || "";
    el.classList.toggle("hidden", !txt && !opts.added);
    mixApplyLayerStyles(role);
  });
}
function mixAddTextLayer() {
  // 工具条「＋ 添加文字」：在预览区添加一层可编辑文字并立即进入编辑
  const free = CE_ROLES.filter((r) => r !== "subtitle" && !((MIX.coverTextOpts || {})[r] || {}).added);
  const role = free.length ? free[0] : "title";
  MIX.coverTextOpts = MIX.coverTextOpts || {};
  MIX.coverTextOpts[role] = MIX.coverTextOpts[role] || {};
  MIX.coverTextOpts[role].added = true;
  const el = ceLayer(role);
  if (!el) return;
  el.textContent = "";
  el.classList.remove("hidden", "ce-txt-empty");
  mixSetActiveRole(role);
  mixApplyLayerStyles(role);
  requestAnimationFrame(() => { el.focus(); });
}
function mixCoverStickerOverlay() {
  const layer = $("mixCoverStkLayer");
  if (!layer) return;
  if (MIX.coverLayered) { layer.innerHTML = ""; return; }
  const wrap = $("mixCoverBgWrap");
  const baseW = wrap && wrap.clientWidth ? wrap.clientWidth : 264;
  layer.innerHTML = "";
  (MIX.coverStickers || []).forEach((s, i) => {
    const span = document.createElement("span");
    span.className = "stk-cell";
    span.dataset.i = String(i);
    span.textContent = s.char || "⭐";
    span.title = "拖动移动 · 右上角旋转 · 右下角缩放 · 双击删除";
    span.style.left = (Number(s.x != null ? s.x : 0.85) * 100).toFixed(1) + "%";
    span.style.top = (Number(s.y != null ? s.y : 0.12) * 100).toFixed(1) + "%";
    const px = Math.max(16, Math.round((Number(s.size) || 0.11) * baseW));
    span.style.fontSize = px + "px";
    span.style.transform = (Number(s.rot) || 0) ? `rotate(${Number(s.rot)}deg)` : "none";
    layer.appendChild(span);
  });
  stickerTipUpdate();
}

/* 贴纸在预览区的直接操作：拖动 / 右上角旋转 / 右下角缩放 / 双击删除 */
function bindCoverStickerLayer() {
  const layer = $("mixCoverStkLayer");
  if (!layer || layer._bound) return;
  layer._bound = true;
  let drag = null;
  layer.addEventListener("mousedown", (ev) => {
    const cell = ev.target.closest(".stk-cell");
    if (!cell) return;
    ev.preventDefault();
    ev.stopPropagation();
    const i = Number(cell.dataset.i);
    const s = (MIX.coverStickers || [])[i];
    if (!s) return;
    const wrap = $("mixCoverBgWrap");
    const wr = wrap ? wrap.getBoundingClientRect() : { left: 0, top: 0, width: 264, height: 400 };
    const rect = cell.getBoundingClientRect();
    const nearR = ev.clientX >= rect.right - 20;
    let mode = "move";
    if (nearR && ev.clientY <= rect.top + 24) mode = "rotate";
    else if (nearR && ev.clientY >= rect.bottom - 24) mode = "scale";
    const cx = rect.left + rect.width / 2, cy = rect.top + rect.height / 2;
    drag = {
      i, mode, cell, wr, rect,
      startX: ev.clientX, startY: ev.clientY,
      startSize: Number(s.size) || 0.11,
      startRot: Number(s.rot) || 0,
      cx, cy,
      a0: Math.atan2(ev.clientY - cy, ev.clientX - cx),
      d0: Math.hypot(ev.clientX - cx, ev.clientY - cy) || 1,
    };
    CELL_ACTIVE(cell, true);
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp, { once: true });
  });
  layer.addEventListener("dblclick", (ev) => {
    const cell = ev.target.closest(".stk-cell");
    if (!cell) return;
    const i = Number(cell.dataset.i);
    (MIX.coverStickers || []).splice(i, 1);
    mixCoverStickerOverlay();
  });
  function CELL_ACTIVE(cell, on) {
    layer.querySelectorAll(".stk-cell.stk-active").forEach((x) => x.classList.remove("stk-active"));
    if (on) cell.classList.add("stk-active");
  }
  function onMove(ev) {
    if (!drag) return;
    const s = (MIX.coverStickers || [])[drag.i];
    if (!s) return;
    const w = drag.wr.width || 264, h = drag.wr.height || 400;
    if (drag.mode === "move") {
      const dx = ev.clientX - drag.startX, dy = ev.clientY - drag.startY;
      const nx = (drag.rect.left - drag.wr.left + dx) / w;
      const ny = (drag.rect.top - drag.wr.top + dy) / h;
      s.x = Math.min(1, Math.max(-0.05, nx));
      s.y = Math.min(1, Math.max(-0.05, ny));
      drag.cell.style.left = (s.x * 100).toFixed(1) + "%";
      drag.cell.style.top = (s.y * 100).toFixed(1) + "%";
    } else if (drag.mode === "scale") {
      const d = Math.hypot(ev.clientX - drag.cx, ev.clientY - drag.cy) || 1;
      s.size = Math.min(0.5, Math.max(0.03, drag.startSize * (d / drag.d0)));
      drag.cell.style.fontSize = Math.round(s.size * w) + "px";
    } else if (drag.mode === "rotate") {
      const a = Math.atan2(ev.clientY - drag.cy, ev.clientX - drag.cx);
      let deg = Math.round(drag.startRot + (a - drag.a0) * 180 / Math.PI);
      while (deg > 180) deg -= 360;
      while (deg < -180) deg += 360;
      if (Math.abs(deg) < 4) deg = 0;
      s.rot = deg;
      drag.cell.style.transform = deg ? `rotate(${deg}deg)` : "none";
    }
  }
  function onUp() {
    if (drag) CELL_ACTIVE(drag.cell, false);
    drag = null;
    document.removeEventListener("mousemove", onMove);
    stickerTipUpdate();
  }
}
function mixSyncStyleBar(role) {
  const opts = (MIX.coverTextOpts || {})[role] || {};
  $("mixFontFamily").value = opts.font || "";
  $("mixFontSize").value = opts.size != null ? String(opts.size) : "";
  $("mixFontColor").value = opts.color || "#ffd166";
  $("mixFontStroke").value = opts.stroke != null ? String(opts.stroke) : "";
  $("mixFontBold").checked = opts.bold !== false; // 未显式设置时默认加粗
}
function mixSetActiveRole(role) {
  MIX.coverActiveRole = role;
  CE_ROLES.forEach((r) => ceLayer(r) && ceLayer(r).classList.toggle("ce-txt-active", r === role));
  mixSyncStyleBar(role);
}
// 点击预览区/页面其他区域 → 取消文字层选中态（浅蓝背景板消失）
function bindCeDeselect() {
  document.addEventListener("mousedown", (ev) => {
    if (ev.target.closest(".ce-txt-layer") || ev.target.closest("#mixStyleBar")
      || ev.target.closest(".ce-panel-text") || ev.target.closest(".ce-vtab-btn")) return;
    CE_ROLES.forEach((r) => ceLayer(r) && ceLayer(r).classList.remove("ce-txt-active"));
  });
}
function bindCeTextLayers() {
  CE_ROLES.forEach((role) => {
    const el = ceLayer(role);
    if (!el) return;
    el.contentEditable = CE_ROLE_META[role].fixed ? "false" : "plaintext-only";
    el.spellcheck = false;
    // 拖拽：层体移动位置，右下角手柄缩放大小（B 站式直接操作文字）
    let drag = null;
    el.addEventListener("mousedown", (ev) => {
      // 右下角缩放柄：坐标落在层右下 18px 区域 → 缩放模式（伪元素手柄不可捕获事件，用坐标判定）
      const rect = el.getBoundingClientRect();
      const onResize = !CE_ROLE_META[role].fixed
        && rect.height >= 26 && rect.width >= 26
        && ev.clientX >= rect.right - 16 && ev.clientY >= rect.bottom - 16;
      if (ev.target.closest(".ce-resize") || onResize) {
        ev.preventDefault();
        const wrap = $("mixCoverBgWrap");
        const baseW = wrap && wrap.clientWidth ? wrap.clientWidth : 264;
        const opts = (MIX.coverTextOpts || {})[role] || {};
        const startX = ev.clientX;
        const startSize = opts.size != null ? Number(opts.size) : CE_ROLE_META[role].defSize;
        drag = { mode: "resize", startX, startSize, baseW };
        document.addEventListener("mousemove", onMove);
        document.addEventListener("mouseup", onUp, { once: true });
        return;
      }
      // 顶部旋转柄：画布上方 4~24px、水平居中亚 26px 区域内 → 旋转模式（仅分层模板支持旋转）
      const onRotate = !CE_ROLE_META[role].fixed
        && ev.clientY < rect.top - 3 && ev.clientY > rect.top - 26
        && Math.abs(ev.clientX - (rect.left + rect.width / 2)) < 26;
      if (onRotate) {
        ev.preventDefault();
        if (MIX.coverLayered) {
          toast("分层模板请直接在画布上的文字块／贴纸右上角拖动旋转，右下角缩放");
        } else {
          toast("文字旋转需要在分层模板下使用；当前为旧版固定排版模板，文字可用右下角手柄放大缩小", true);
        }
        return;
      }
      if (!el.classList.contains("ce-txt-active")) mixSetActiveRole(role);
      const wrap = $("mixCoverBgWrap");
      const wr = wrap && wrap.getBoundingClientRect();
      drag = {
        mode: "move",
        startX: ev.clientX, startY: ev.clientY,
        elRect: rect, wrapRect: wr,
        moved: false,
      };
      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp, { once: true });
    });
    function onMove(ev) {
      if (!drag) return;
      const wrap = $("mixCoverBgWrap");
      const baseW = wrap && wrap.clientWidth ? wrap.clientWidth : 264;
      const opts = (MIX.coverTextOpts || {})[role] || {};
      MIX.coverTextOpts = MIX.coverTextOpts || {};
      if (drag.mode === "move") {
        const dx = ev.clientX - drag.startX, dy = ev.clientY - drag.startY;
        if (!drag.moved && Math.abs(dx) + Math.abs(dy) < 5) return; // 阈值内视为点击
        drag.moved = true;
        el.blur();
        const w = drag.wrapRect ? drag.wrapRect.width : baseW;
        const h = drag.wrapRect ? drag.wrapRect.height : baseW * 1.78;
        if (role === "subtitle") {
          // 字幕层：按中心点定位，靠近画布中线自动吸附并显示中线提示
          const left = drag.elRect.left - (drag.wrapRect ? drag.wrapRect.left : 0) + dx;
          const top = drag.elRect.top - (drag.wrapRect ? drag.wrapRect.top : 0) + dy;
          const halfW = Math.min(0.46, (drag.elRect.width / 2) / w);
          const halfH = Math.min(0.46, (drag.elRect.height / 2) / h);
          let cx = Math.min(1 - halfW, Math.max(halfW, (left + drag.elRect.width / 2) / w));
          let cy = Math.min(1 - halfH, Math.max(halfH, (top + drag.elRect.height / 2) / h));
          // 吸附阈值按像素算（12px），与画面尺寸无关，靠近中线即吸住
          const snapX = 12 / w, snapY = 12 / h;
          const gv = $("mixGuideV"), gh = $("mixGuideH");
          if (Math.abs(cx - 0.5) < snapX) cx = 0.5;
          if (Math.abs(cy - 0.5) < snapY) cy = 0.5;
          if (gv) gv.classList.toggle("hidden", cx !== 0.5);
          if (gh) gh.classList.toggle("hidden", cy !== 0.5);
          opts.cx = cx; opts.cy = cy;
          MIX.coverTextOpts[role] = opts;
          mixApplyLayerStyles(role);
          return;
        }
        // 居中定位依赖 translateX(-50%)，拖拽定位需清除它，否则层会跳半宽
        el.style.transform = "none";
        const nx = Math.min(0.88, Math.max(0.01, ((drag.elRect.left - (drag.wrapRect ? drag.wrapRect.left : 0)) + dx) / w));
        const ny = Math.min(0.86, Math.max(0.01, ((drag.elRect.top - (drag.wrapRect ? drag.wrapRect.top : 0)) + dy) / h));
        opts.x = nx; opts.y = ny;
        mixApplyLayerStyles(role);
      } else if (drag.mode === "resize") {
        const dRatio = (ev.clientX - drag.startX) / drag.baseW;
        opts.size = Math.min(0.34, Math.max(0.03, drag.startSize + dRatio));
        mixApplyLayerStyles(role);
      } else if (drag.mode === "rotate") {
        const a = Math.atan2(ev.clientY - drag.cy, ev.clientX - drag.cx);
        let deg = drag.startRot + (a - drag.a0) * 180 / Math.PI;
        deg = Math.round(deg);
        while (deg > 180) deg -= 360;
        while (deg < -180) deg += 360;
        if (Math.abs(deg) < 4) deg = 0; // 轻微手抖吸附回正
        opts.rot = deg;
        MIX.coverTextOpts[role] = opts;
        mixApplyLayerStyles(role);
      }
    }
    function onUp() {
      drag = null;
      document.removeEventListener("mousemove", onMove);
      const gv = $("mixGuideV"), gh = $("mixGuideH");
      if (gv) gv.classList.add("hidden");
      if (gh) gh.classList.add("hidden");
    }
    el.addEventListener("click", (ev) => {
      if (drag && drag.moved) { ev.stopPropagation(); return; }
      mixSetActiveRole(role);
    });
    if (!CE_ROLE_META[role].fixed) {
    el.addEventListener("input", () => {
      let v = el.textContent;
      // 仅当出现换行时才重写层内容（单行化）；否则保留浏览器原生内容，避免打断输入法组合与光标
      if (v.includes("\n")) { v = v.replace(/\n/g, ""); el.textContent = v; }
      if (CE_ROLE_META[role].inputEl()) CE_ROLE_META[role].inputEl().value = v;
      mixApplyLayerStyles(role);
    });
    el.addEventListener("blur", () => {
      const v = (el.textContent || "").replace(/\n/g, "").trim();
      const opts = (MIX.coverTextOpts || {})[role] || {};
      if (!v && !opts.added) {
        el.classList.add("hidden");
        if (CE_ROLE_META[role].inputEl()) CE_ROLE_META[role].inputEl().value = "";
      }
    });
    el.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); el.blur(); }
      if (ev.key === "Escape") { el.blur(); }
    });
    }
  });
  bindCeDeselect();
  mixSetActiveRole(MIX.coverActiveRole || "title");
}

/* 封面预览：画布按「成片比例」显示（9:16 竖版 / 16:9 横版，高度不变，宽度按比例收放居中） */
function mixApplyRatioToCanvas() {
  const wrap = $("mixCoverBgWrap");
  const preview = $("mixCoverPreview");
  if (!wrap || !preview) return;
  const pad = 24; // cover-preview padding 12×2
  const availH = Math.max((preview.clientHeight || 360) - pad, 120);
  const availW = Math.max((preview.clientWidth || 600) - pad, 120);
  const r = MIX.coverRatio || MIX.ratio || "16:9";
  if (r === "9:16") {
    const w = Math.min(availH * 9 / 16, availW);
    wrap.style.width = Math.round(w) + "px";
    wrap.style.height = Math.round(w * 16 / 9) + "px";
  } else {
    const w = Math.min(availW, availH * 16 / 9);
    wrap.style.width = Math.round(w) + "px";
    wrap.style.height = Math.round(w * 9 / 16) + "px";
  }
}
window.addEventListener("resize", () => { if ($("mixCoverBgWrap")) mixApplyRatioToCanvas(); });
async function mixCoverRefresh() {
  const box = $("mixCoverPreview");
  if (!box) return;
  // 每次刷新递增序号，防止旧模板/旧帧的异步请求晚到后覆盖当前底图
  const _seq = ++_coverRefreshSeq;
  clearTimeout(_cvTimer);
  mixApplyRatioToCanvas();
  mixRenderLayeredCanvas();
  mixApplyBgPreviewStyle();
  // 上传封面模式：直接渲染上传图为预览
  if (MIX.coverMode === "upload") {
    const uImg = $("mixCoverUploadImg");
    const uEmpty = $("mixCoverUploadEmpty");
    if (!uImg) return;
    if (!MIX.coverUploadPic) { uImg.classList.add("hidden"); if (uEmpty) uEmpty.classList.remove("hidden"); return; }
    if (uEmpty) uEmpty.classList.add("hidden");
    clearTimeout(_cvTimer);
    _cvTimer = setTimeout(async () => {
      try {
        const d = await api("/api/mix/cover-render", {
          method: "POST",
          body: JSON.stringify({ template: "direct", bg: MIX.coverUploadPic }),
          headers: { "Content-Type": "application/json" },
        });
        if (d && d.ok && d.url) { uImg.src = d.url; uImg.classList.remove("hidden"); }
      } catch (e) {}
    }, 250);
    return;
  }
  if (!MIX.useCover) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  const img = $("mixCoverPrevImg");
  const empty = $("mixCoverEmpty");
  if (!MIX.coverTemplate && !MIX.coverUpload && !MIX.coverVideo && !MIX.coverBg) {
    mixCoverLoadingHide();
    img.classList.add("hidden");
    if (empty) empty.classList.remove("hidden");
    return;
  }
  if (empty) empty.classList.add("hidden");
  // 分层模板：预览区显示用户选中的视频帧作底图，可编辑图层覆盖在帧上
  if (MIX.coverLayered && MIX.coverLayerTpl) {
    const wrap = $("mixCoverBgWrap");
    img.classList.add("hidden");
    img.removeAttribute("src");
    if (wrap) { wrap.classList.remove("has-frame"); wrap.classList.remove("has-bg"); }
    const useFrame = !!(MIX.coverBaseFrame && MIX.coverVideo && (MIX.coverFrames || []).length);
    if (useFrame) {
      let best = null, bd = Infinity;
      (MIX.coverFrames || []).forEach((f) => {
        const dd = Math.abs(Number(f.t) - Number(MIX.coverFrameT || 0));
        if (dd < bd) { bd = dd; best = f; }
      });
      if (best && best.url) {
        img.src = best.url;
        img.classList.remove("hidden");
        if (wrap) wrap.classList.add("has-frame");
        mixApplyBgPreviewStyle();
      }
      // 缩略图先顶上，再异步换成同时间点的高清帧；只接受本次刷新的结果
      const _ft = Number(MIX.coverFrameT || 0);
      api("/api/mix/cover-render", {
        method: "POST",
        body: JSON.stringify({ mode: "bg", video: MIX.coverVideo, frame_t: _ft }),
        headers: { "Content-Type": "application/json" },
      }).then((d) => {
        if (_seq !== _coverRefreshSeq) return;
        if (!MIX.coverBaseFrame || Math.abs(Number(MIX.coverFrameT || 0) - _ft) > 0.001) return;
        if (d && d.ok && d.url) {
          img.src = d.url;
          img.classList.remove("hidden");
          if (wrap) wrap.classList.add("has-frame");
          mixApplyBgPreviewStyle();
        }
      }).catch(() => {});
    } else if (MIX.coverBg) {
      img.src = MIX.coverBg.startsWith("/") || MIX.coverBg.startsWith("http") ? MIX.coverBg : "/" + MIX.coverBg;
      img.classList.remove("hidden");
      if (wrap) wrap.classList.add("has-bg");
      mixApplyBgPreviewStyle();
    }
    mixCoverLoadingHide();
    return;
  }
  // 文字/贴纸层实时渲染（不请求、不重载图）
  mixCoverTextOverlay();
  mixCoverStickerOverlay();
  clearTimeout(_cvTimer);
  _cvTimer = setTimeout(async () => {
    if (_seq !== _coverRefreshSeq) return;
    // 只请求纯底图（帧走缓存：同一视频同一时间点仅抽一次；模板/上传图稳定 URL）
    let pct = 5;
    mixCoverLoadingShow(pct);
    const iv = setInterval(() => {
      pct = Math.min(90, pct + Math.ceil(Math.random() * 8));
      mixCoverLoadingShow(pct);
    }, 130);
    const done = () => { clearInterval(iv); mixCoverLoadingHide(); };
    try {
      if (MIX.coverSrcMode === "video" && !MIX.coverVideo) {
        const c0 = (MIX.coverCandidates || [])[0];
        if (c0 && c0.path) MIX.coverVideo = c0.path;
      }
      const body = (MIX.coverSrcMode === "video" && MIX.coverVideo)
        ? { mode: "bg", video: MIX.coverVideo, frame_t: MIX.coverFrameT || 0 }
        : { mode: "bg", template: MIX.coverStyle || "", bg: (MIX.coverLayered && MIX.coverBg ? MIX.coverBg : (MIX.coverUpload || "")) };
      const d = await api("/api/mix/cover-render", {
        method: "POST",
        body: JSON.stringify(body),
        headers: { "Content-Type": "application/json" },
      });
      if (_seq !== _coverRefreshSeq) { clearInterval(iv); return; }
      if (d && d.ok && d.url) {
        const pre = new Image();
        pre.onload = () => {
          if (_seq !== _coverRefreshSeq) { clearInterval(iv); return; }
          const want = location.origin + d.url;
          if (img.src !== want) img.src = d.url; // 同背景 URL 不变 → 绝不重载
          img.classList.remove("hidden");
          mixApplyBgPreviewStyle();
          clearInterval(iv);
          mixCoverLoadingShow(100);
          setTimeout(mixCoverLoadingHide, 300);
        };
        pre.onerror = done;
        pre.src = d.url;
      } else { done(); }
    } catch (e) { done(); }
  }, 350);
}
function mixCoverLoadingShow(pct) {
  const l = $("mixCoverLoading");
  if (!l) return;
  l.classList.remove("hidden");
  const t = $("mixCoverLoadingTxt");
  if (t) t.textContent = Math.max(0, Math.min(100, pct)) + "%";
}
function mixCoverLoadingHide() {
  const l = $("mixCoverLoading");
  if (l) l.classList.add("hidden");
}

async function mixGenerate() {
  const btn = $("btnMixGenerate");
  if (btn.disabled) return;
  // 校验
  const audioMode = MIX.mode;
  let text = $("mixText").value.trim();
  if (audioMode === "tts" && !text) { toast("请先输入文案（或切换为上传音频）", true); return; }
  if (audioMode === "tts" && text.length > 2000) { toast("文案过长（最多 2000 字）", true); return; }
  if ((audioMode === "audio" || audioMode === "rec") && !MIX.audioRel) { toast(audioMode === "rec" ? "请先录制一段音频" : "请先上传音频", true); return; }
  // 生成数量：只允许整数 1~100
  let count = parseInt(($("mixCount") && $("mixCount").value) || "1", 10);
  if (!Number.isFinite(count) || count < 1) count = 1;
  if (count > 100) count = 100;

  // 批量标题：最多 30 字，生成时按“标题=日期_编号”命名；等号及之后内容发布前会去掉
  const title = (($("mixTitle") && $("mixTitle").value) || "").trim().replace("＝", "=").split("=", 1)[0].trim().slice(0, 30);
  // 输出分辨率：默认 720P，只允许 480P / 720P / 1080P
  const resSel = $("mixResolution");
  const resolution = resSel && ["480P", "720P", "1080P"].includes(resSel.value) ? resSel.value : "720P";

  const payload = {
    mode: MIX.seg,
    audio_mode: audioMode === "rec" ? "audio" : audioMode,
    text: audioMode === "tts" ? text : "",
    audio_rel: MIX.audioRel,
    ratio: MIX.ratio,
    resolution: resolution,
    voice: $("mixVoiceSelect").value,
    count: count,
    title: title,
    save_dir: (($("mixSaveDir") && $("mixSaveDir").value.trim()) || MIX.saveDir || MIX.libRoot || ""),
    cover_src: MIX.coverMode === "upload"
      ? (MIX.coverUploadPic || "")
      : (MIX.coverBaseFrame ? "" : (MIX.coverLayered ? (MIX.coverBg || "") : (MIX.coverUpload || MIX.coverTemplate || ""))),
    cover_style: MIX.coverMode === "upload" ? "direct" : (MIX.coverLayered ? "" : (MIX.coverStyle || "")),
    cover_layers: MIX.coverMode === "upload" ? null : (MIX.coverLayered ? (MIX.coverLayers || []) : null),
    cover_bg_opts: (MIX.coverMode === "upload" || MIX.coverBaseFrame) ? null : (MIX.coverLayered ? (MIX.coverBgOpts || {}) : null),
    cover_title: MIX.coverTitle,
    cover_subtitle: MIX.coverSubtitle,
    cover_subtitle2: MIX.coverSubtitle2,
    cover_stickers: MIX.coverLayered ? [] : (MIX.coverStickers || []),
    cover_text_opts: MIX.coverLayered ? null : (MIX.coverTextOpts || null),
    cover_video: MIX.coverMode === "upload" ? "" : ((MIX.coverBaseFrame || MIX.coverSrcMode === "video") ? (MIX.coverVideo || "") : ""),
    cover_frame_t: MIX.coverMode === "upload" ? null : ((MIX.coverBaseFrame || MIX.coverSrcMode === "video") ? (MIX.coverFrameT || 0) : null),
    cover_random: MIX.coverRandom,
    subtitle: MIX.subtitle,
    subtitle_style: MIX.subtitle ? mixSubSubtitleStyle() : null,
    subtitle_industry: MIX.subtitleIndustry || "general",
    // 默认屏蔽素材原声；取消勾选才保留
    keep_original_audio: !MIX.muteOriginal,
    // 背景音乐：智能匹配（后端逐条抽曲，不暴露曲目）/ 自定义 / 关闭
    bgm_enabled: MIX.bgmMode === "custom" ? (!!MIX.bgmFile && !!MIX.bgmOn) : !!MIX.bgmOn,
    bgm_mode: MIX.bgmMode === "custom" ? "custom" : "auto",
    bgm_file: MIX.bgmMode === "custom" ? (MIX.bgmFile || "") : "",
    bgm_lock: false,
    // 标题挂载：懒人封面模板1 只在成片开头 2 秒，模板2 全程；其他封面不烧标题
    title_overlay: MIX.coverMode === "upload" ? "" : (MIX.coverTitleOverlay || ""),
    bgm_industry: MIX.bgmIndustry || "餐饮",
    bgm_style: "",
    // 智能模式固定用标准音量（不露音量条）；自定义沿用滑条
    bgm_volume: MIX.bgmMode === "custom" ? (MIX.bgmVolume || 20) : 20,
  };
  if (MIX.seg === "lazy") {
    // 懒人：素材文件夹为唯一来源；视频开头可选，不设时长（按素材原长）
    if (!MIX.tailDir) { toast("请选择素材文件夹（视频中间和结尾从这里随机抽）", true); return; }
    payload.head_type = MIX.headFile ? "fixed" : "random";
    payload.head_video = MIX.headFile || "";
    payload.head_seconds = 0;
    payload.tail_source = "folder";
    payload.tail_dir = MIX.tailDir;
    payload.tail_multi = true;
    payload.tail_seg_min = MIX.segMin;
    payload.tail_seg_max = MIX.segMax;
    payload.tail_seg_count = null;
    payload.tail_mirror = MIX.tailMirror;
    payload.tail_zoom = MIX.tailZoom;
  } else {
    const groups = proGroups().map((g, i) => ({
      enabled: true,
      source_type: g.source,
      dir: g.source === "folder" ? g.dir : "",
      file: g.source === "file" ? g.file : "",
      seconds: g.sec,
      mirror: i === 0 ? false : g.mirror,
      keep_original: !!g.keepOriginal,
    }));
    if (groups.some((g) => (g.source_type === "file" ? !g.file : !g.dir))) {
      toast("每一段都要选择固定视频或素材文件夹", true); return;
    }
    payload.groups = groups;
    payload.pro_tail_mirror = MIX.proTailMirror;
    payload.pro_tail_zoom = MIX.proTailZoom;
  }

  btn.disabled = true;
  $("mixGenHint").textContent = "";
  try {
    const d = await api("/api/mix/generate", { method: "POST", body: JSON.stringify(payload), headers: { "Content-Type": "application/json" } });
    if (!d.ok) { $("mixGenHint").textContent = d.message || "生成失败"; toast(d.message || "生成失败", true); return; }
    const ids = d.ids || [d.id];
    const task = {
      key: Date.now() + "_" + Math.random().toString(36).slice(2, 6),
      name: (title || payload.text || "上传音频驱动").slice(0, 16),
      count: ids.length, ids: ids, done: 0, failed: 0, status: "queued", error: "",
      created: new Date().toLocaleTimeString("zh-CN", { hour12: false }),
      inLibrary: d.in_library !== false,
      saveDir: d.save_dir || payload.save_dir || "",
      libraryRel: d.library_rel || ""
    };
    MIX.mixTasks.unshift(task);
    if (MIX.mixTasks.length > 15) MIX.mixTasks.length = 15;
    renderMixTasks();
    mixPollTask(task);
  } catch (e) {
    toast("提交失败：" + (e.message || ""), true);
  } finally {
    btn.disabled = false;
  }
}

function renderMixTasks() {
  const list = $("mixTaskList");
  const cnt = $("mixTaskCount");
  if (!list) return;
  if (cnt) cnt.textContent = MIX.mixTasks.length ? MIX.mixTasks.length + " 条" : "";
  if (!MIX.mixTasks.length) {
    list.innerHTML = `<div class="mix-task-empty">暂无混剪任务。开始混剪后，任务进度会显示在这里（最多保留 15 条，最新在前）。</div>`;
    try { localStorage.setItem(MIX.mixTasksKey, JSON.stringify(MIX.mixTasks)); } catch (e) {}
    return;
  }
  list.innerHTML = MIX.mixTasks.map((t) => {
    const statusCls = t.status === "done" ? "done" : (t.status === "failed" ? "failed" : "running");
    const statusTxt = t.status === "done" ? "混剪完成" : (t.status === "failed" ? "混剪失败" : (t.status === "queued" ? "排队中" : "混剪中"));
    const pct = Math.min(100, Math.round(t.progress || 0));
    const viewBtn = t.status === "done"
      ? (t.inLibrary === false
          ? `<button class="btn small secondary" data-task-open="${esc(t.key)}">打开保存文件夹</button>`
          : `<button class="btn small primary" data-task-view="${esc(t.key)}">进入视频查看</button>`)
      : "";
    const errTxt = t.error ? `<span style="color:#ef5350">${esc(t.error)}</span>` : "";
    const delBtn = `<button class="btn small ghost danger" data-task-del="${esc(t.key)}" type="button"><svg><use href="#i-trash"/></svg>删除任务</button>`;
    return `<div class="mix-task-item ${statusCls}" data-key="${esc(t.key)}">
      <div class="mix-task-head">
        <span class="mix-task-name">${esc(t.name || "混剪任务")}</span>
        <span class="mix-task-meta">${t.count} 条 · ${esc(t.created)}</span>
      </div>
      <div class="mix-task-track"><div class="mix-task-bar" style="width:${pct}%"></div></div>
      <div class="mix-task-foot">
        <span>${statusTxt}（${t.done}/${t.count}）${errTxt}</span>
        <span class="mix-task-actions">${viewBtn}${delBtn}</span>
      </div>
    </div>`;
  }).join("");
  const clearBtn = $("mixTaskClearDone");
  if (clearBtn) {
    const finished = MIX.mixTasks.filter(t => t.status === "done" || t.status === "failed").length;
    clearBtn.disabled = !finished;
    clearBtn.title = finished ? `清空 ${finished} 条已完成/失败任务` : "暂无已完成或失败任务";
  }
  list.querySelectorAll("[data-task-del]").forEach((b) => {
    b.addEventListener("click", () => {
      const key = b.dataset.taskDel;
      const idx = MIX.mixTasks.findIndex(t => t.key === key);
      if (idx < 0) return;
      const task = MIX.mixTasks[idx];
      task._deleted = true;
      MIX.mixTasks.splice(idx, 1);
      renderMixTasks();
      toast("已删除该任务记录");
    });
  });
  list.querySelectorAll("[data-task-view]").forEach((b) => {
    b.addEventListener("click", () => {
      const task = MIX.mixTasks.find(t => t.key === b.dataset.taskView);
      switchTab("library");
      loadVideos(task && task.libraryRel ? task.libraryRel : "");
    });
  });
  list.querySelectorAll("[data-task-open]").forEach((b) => {
    b.addEventListener("click", () => {
      const task = MIX.mixTasks.find(t => t.key === b.dataset.taskOpen);
      if (task && task.ids && task.ids.length) openVideoFolder(task.ids[0]);
      else toast("保存位置不可用", true);
    });
  });
  // 持久化到 localStorage（刷新/重启后历史任务仍展示）
  try { localStorage.setItem(MIX.mixTasksKey, JSON.stringify(MIX.mixTasks)); } catch (e) {}
}

function restoreMixTasks() {
  // 页面打开时恢复历史任务（最近 15 条，最新在前）；进行中任务标记为已中断
  try {
    const raw = localStorage.getItem(MIX.mixTasksKey);
    if (!raw) return;
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return;
    MIX.mixTasks = arr.slice(0, 15).map((t) => {
      if (t.status === "running" || t.status === "queued") {
        t.status = "failed";
        t.error = t.error || "上次会话中断";
        t.progress = t.progress || 100;
      }
      return t;
    });
  } catch (e) {}
}

function mixPollTask(task) {
  if (!task || task.status === "done" || task.status === "failed") return;
  const timer = setInterval(async () => {
    if (task._deleted || !MIX.mixTasks.includes(task)) {
      clearInterval(timer);
      return;
    }
    try {
      let done = 0, failed = 0, curStage = "", curPct = 0;
      for (const id of task.ids) {
        const d = await api("/api/videos/" + id);
        const v = d.video;
        if (!v) continue;
        if (v.status === "done") { done++; continue; }
        if (v.status === "error" || v.status === "failed") { failed++; continue; }
        curStage = v.stage || curStage;
        curPct = Math.max(curPct, stageToPct(v.stage || ""));
      }
      task.done = done; task.failed = failed;
      if (done + failed >= task.ids.length) {
        task.status = failed && failed === task.ids.length ? "failed" : "done";
        task.progress = 100;
        clearInterval(timer);
        renderMixTasks();
        if (task.status === "done") {
          toast(task.inLibrary === false ? "混剪完成，已保存到指定文件夹（未进入视频库）" : "混剪完成，已进入视频库");
        } else {
          toast("部分混剪任务失败", true);
        }
        return;
      }
      task.status = "running";
      task.progress = ((done + failed) / task.ids.length) * 100 + curPct / task.ids.length;
      task.stage = curStage;
      renderMixTasks();
    } catch (e) {
      // 轮询失败静默重试
    }
  }, 1500);
}

function stageToPct(stage) {
  const s = stage || "";
  if (s.includes("排队")) return 5;
  if (s.includes("音频")) return 25;
  if (s.includes("语音合成") || s.includes("合成")) return 40;
  if (s.includes("拼接")) return 70;
  if (s.includes("封面")) return 88;
  if (s.includes("字幕")) return 92;
  if (s.includes("完成")) return 100;
  return 50;
}

/* ---------------- 多平台发布 ---------------- */
const PUB = { videos: [], platforms: [], selVideos: new Set(), selPlatforms: new Set(),
             tasks: [], stageMap: {}, poll: null,
             page: 1, pageSize: 9, src: "lib", localFiles: [],
             libRoot: "", libRel: "", libFolders: [], libVideos: [],
             commonTopics: [], commonTags: [], batchTopics: [], tags: [], batchMode: false,
             singleKey: "", autoTitle: "", videoNames: {},
             acct: {}, busy: {} };

async function publishOnEnter() {
  if (PUB.poll) return;
  $("pubStartBtn").onclick = pubStart;
  $("pubScheduleBtn").onclick = pubOpenSchedule;
  $("pubScheduleX").onclick = pubCloseSchedule;
  $("pubScheduleCancel").onclick = pubCloseSchedule;
  $("pubScheduleOk").onclick = pubConfirmSchedule;
  $("pubScheduleMask").onclick = (e) => { if (e.target === $("pubScheduleMask")) pubCloseSchedule(); };
  ["pubSchedDate", "pubSchedTime"].forEach(id => {
    const el = $(id);
    if (el) el.addEventListener("input", pubUpdateSchedPreview);
  });
  document.querySelectorAll(".pub-sched-quick button").forEach(b => {
    b.onclick = () => {
      const min = Number(b.dataset.min) || 10;
      pubSetSchedMoment(Date.now() + min * 60000);
      pubUpdateSchedPreview();
    };
  });
    $("pubClearBtn").onclick = pubClearDone;
  $("pubSelAllPage").onclick = pubSelectAllPage;
  $("pubLocalPick").onclick = () => $("pubLocalFile").click();
  $("pubLocalFile").onchange = pubUploadLocal;
  $("pubAddTopic").onclick = () => pubAddTopicNow($("pubTopicInput").value);
  $("pubTopicInput").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); pubAddTopicNow($("pubTopicInput").value); } });
  $("pubAddTag").onclick = () => pubAddTagNow($("pubTagInput").value);
  $("pubTagInput").addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); pubAddTagNow($("pubTagInput").value); } });
  $("pubTitle").addEventListener("input", () => { $("pubTitleCount").textContent = Math.min($("pubTitle").value.length, 30) + "/30"; });
  $("pubDesc").addEventListener("input", () => {
    const v = $("pubDesc").value; if (v.length > 1000) $("pubDesc").value = v.slice(0, 1000);
  });
  document.querySelectorAll(".pub-src-tab").forEach(b => {
    b.onclick = () => pubSwitchSrc(b.dataset.src);
  });
  await Promise.all([pubLoadVideos(), pubLoadPlatforms(), pubLoadTasks(), pubLoadCommon()]);
  PUB.poll = setInterval(pubLoadTasks, 2000);
}

function pubSwitchSrc(src) {
  PUB.src = src;
  document.querySelectorAll(".pub-src-tab").forEach(b => b.classList.toggle("active", b.dataset.src === src));
  $("pubLibPane").classList.toggle("hidden", src !== "lib");
  $("pubLocalPane").classList.toggle("hidden", src !== "local");
}

function pubSelCount() { return PUB.selVideos.size + PUB.localFiles.length; }

function cleanPublishTitle(name) {
  let s = String(name || "").trim();
  s = s.replace(/\.[A-Za-z0-9]{2,5}$/, "").trim();
  // 成片默认命名：标题=日期_编号。发布时只保留第一个等号之前的标题
  const eq = s.search(/[=＝]/);
  if (eq >= 0) s = s.slice(0, eq).trim();
  // 兼容旧版“_日期_编号”命名
  s = s.replace(/[_\-](?:20\d{6}|20\d{2}[-_.]\d{2}[-_.]\d{2})[_\-]\d+$/, "").trim();
  s = s.replace(/[_\-]20\d{6}$/, "").trim();
  s = s.replace(/[_\-]\d+$/, "").trim();
  return s.slice(0, 30);
}

function pubSingleSource() {
  if (PUB.localFiles.length === 1 && PUB.selVideos.size === 0) {
    const f = PUB.localFiles[0];
    return { key: "local:" + (f.rel || f.name), name: f.name || "" };
  }
  if (PUB.localFiles.length === 0 && PUB.selVideos.size === 1) {
    const p = [...PUB.selVideos][0];
    return { key: "lib:" + p, name: PUB.videoNames[p] || (p.split(/[\\/]/).pop() || p).replace(/\.[^.]+$/, "") };
  }
  return null;
}

function pubSyncSingleTitle() {
  const src = pubSingleSource();
  if (!src) {
    PUB.singleKey = "";
    if ($("pubTitle").value.trim() && $("pubTitle").value.trim() === PUB.autoTitle) {
      $("pubTitle").value = "";
      $("pubTitleCount").textContent = "0/30";
    }
    PUB.autoTitle = "";
    return;
  }
  if (src.key === PUB.singleKey) return;
  PUB.singleKey = src.key;
  const t = cleanPublishTitle(src.name);
  PUB.autoTitle = t;
  $("pubTitle").value = t;
  $("pubTitleCount").textContent = Math.min(t.length, 30) + "/30";
}

/* 单条/批量自动切换：选中 1 个=单条（自动显示去掉等号后内容的标题）；≥2 个=批量（隐藏标题/简介，默认标题走同一清洗规则） */
function pubSwitchMode() {
  const batch = pubSelCount() >= 2;
  const modeChanged = PUB.batchMode !== batch;
  PUB.batchMode = batch;
  if (modeChanged) {
    $("pubBatchTip").classList.toggle("hidden", !batch);
    $("pubTitleField").classList.toggle("hidden", batch);
    $("pubDescField").classList.toggle("hidden", batch);
    $("pubBatchTopicBox").classList.toggle("hidden", !batch);
    $("pubTopicOpt").textContent = batch
      ? "（会加到每条视频描述结尾）"
      : "（会加到简介结尾）";
    if (batch) {
      $("pubTitle").value = "";
      $("pubDesc").value = "";
    }
  }
  pubSyncSingleTitle();
  pubRenderCommon();
  pubRenderBatchTopics();
}

function pubRecordCommon(kind, value) {
  const v = String(value || "").trim();
  if (!v) return;
  fetch("/api/publish/common", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action: kind, value: v }),
  }).then(r => r.json()).then(d => {
    if (d.ok) { PUB.commonTopics = d.topics || []; PUB.commonTags = d.tags || []; pubRenderCommon(); }
  }).catch(() => {});
}

async function pubLoadCommon() {
  try {
    const r = await fetch("/api/publish/common");
    const d = await r.json();
    PUB.commonTopics = d.topics || [];
    PUB.commonTags = d.tags || [];
    pubRenderCommon();
  } catch (e) {}
}

function pubRenderCommon() {
  const batch = PUB.batchMode;
  const topics = [...new Set(PUB.commonTopics.flatMap(t => String(t).split("#").map(s => s.trim()).filter(Boolean)))];
  $("pubCommonTopics").innerHTML = topics.length
    ? topics.map(t => `<button class="pub-chip" data-t="${esc(t)}">#${esc(t)}</button>`).join("")
    : `<span class="pub-hint">暂无常用话题</span>`;
  $("pubCommonTopics").querySelectorAll(".pub-chip").forEach(b => {
    b.onclick = () => pubClickCommonTopic(b.dataset.t);
  });
  $("pubCommonTags").innerHTML = PUB.commonTags.length
    ? PUB.commonTags.map(t => `<button class="pub-chip" data-t="${esc(t)}">${esc(t)}</button>`).join("")
    : `<span class="pub-hint">暂无常用标签</span>`;
  $("pubCommonTags").querySelectorAll(".pub-chip").forEach(b => {
    b.onclick = () => pubClickCommonTag(b.dataset.t);
  });
  if (batch) pubRenderBatchTopics();
}

function pubClickCommonTopic(t) {
  if (PUB.batchMode) {
    if (!PUB.batchTopics.includes(t)) { PUB.batchTopics.push(t); pubRenderBatchTopics(); }
  } else {
    const el = $("pubDesc");
    el.value = (el.value ? el.value.replace(/\s+$/, "") + " " : "") + "#" + t + " ";
    if (el.value.length > 1000) el.value = el.value.slice(0, 1000);
  }
  pubRecordCommon("add_topic", t);
}

function pubAddTopicNow(v) {
  v = String(v || "").trim().replace(/^#+/, "");
  if (!v) return;
  if (PUB.batchMode) {
    if (!PUB.batchTopics.includes(v)) { PUB.batchTopics.push(v); pubRenderBatchTopics(); }
  } else {
    const el = $("pubDesc");
    el.value = (el.value ? el.value.replace(/\s+$/, "") + " " : "") + "#" + v + " ";
    if (el.value.length > 1000) el.value = el.value.slice(0, 1000);
  }
  $("pubTopicInput").value = "";
  pubRecordCommon("add_topic", v);
}

function pubRenderBatchTopics() {
  const box = $("pubBatchTopicChips");
  if (!PUB.batchTopics.length) { box.innerHTML = ""; return; }
  box.innerHTML = PUB.batchTopics.map((t, i) => `
    <span class="pub-tag-chip">#${esc(String(t).replace(/^#+/, ""))}<button class="t-x" data-i="${i}">✕</button></span>`).join("");
  box.querySelectorAll(".t-x").forEach(b => { b.onclick = () => { PUB.batchTopics.splice(Number(b.dataset.i), 1); pubRenderBatchTopics(); }; });
}

function pubClickCommonTag(t) {
  if (!PUB.tags.includes(t)) { PUB.tags.push(t); pubRenderTags(); }
  pubRecordCommon("add_tag", t);
}

function pubAddTagNow(v) {
  v = String(v || "").trim().replace(/^#+/, "");
  if (!v) return;
  if (!PUB.tags.includes(v)) {
    PUB.tags.push(v);
    if (PUB.tags.length > 9) PUB.tags = PUB.tags.slice(0, 9);
    pubRenderTags();
  }
  $("pubTagInput").value = "";
  pubRecordCommon("add_tag", v);
}

function pubRenderTags() {
  const el = $("pubTagChips");
  $("pubTagCount").textContent = PUB.tags.length + "/9";
  if (!PUB.tags.length) { el.innerHTML = `<span class="pub-hint">尚未添加标签。</span>`; return; }
  el.innerHTML = PUB.tags.map((t, i) => `
    <span class="pub-tag-chip">${esc(t)}<button class="t-x" data-i="${i}">✕</button></span>`).join("");
  el.querySelectorAll(".t-x").forEach(b => { b.onclick = () => { PUB.tags.splice(Number(b.dataset.i), 1); pubRenderTags(); }; });
}

async function pubLoadPlatforms() {
  try {
    const r = await fetch("/api/publish/platforms");
    const d = await r.json();
    PUB.platforms = d.platforms || [];
    renderPubPlatforms();
    pubRefreshAccts();
  } catch (e) { toast("加载平台失败", true); }
}

async function pubLoadVideos(path) {
  if (typeof path === "string") PUB.libRel = path;
  try {
    const d = await api("/api/library/list?path=" + encodeURIComponent(PUB.libRel || ""));
    PUB.libRoot = d.root || "";
    PUB.libRel = d.path || "";
    PUB.libFolders = d.folders || [];
    PUB.libVideos = d.videos || [];
    PUB.videos = PUB.libVideos;
    PUB.page = 1;
    pubRenderLibPath(d);
    pubRenderLibFolders();
    renderPubVideos();
  } catch (e) { toast("加载视频库失败", true); }
}

function pubRenderLibPath(d) {
  const crumbs = $("pubLibCrumb");
  if (!crumbs || !d) return;
  crumbs.innerHTML = (d.breadcrumbs || []).map((c, i) => {
    const sep = i ? `<span class="lib-crumb-sep">/</span>` : "";
    const last = i === (d.breadcrumbs || []).length - 1;
    const label = i === 0 ? "视频库" : c.name;
    return `${sep}<button type="button" class="lib-crumb${last ? " current" : ""}" data-rel="${esc(c.rel)}" ${last ? "disabled" : ""}>${esc(label)}</button>`;
  }).join("");
  crumbs.querySelectorAll(".lib-crumb:not(.current)").forEach(b => b.addEventListener("click", () => pubLoadVideos(b.dataset.rel)));
}

function pubRenderLibFolders() {
  const grid = $("pubLibFolders");
  if (!grid) return;
  const folders = PUB.libFolders || [];
  grid.classList.toggle("hidden", !folders.length);
  grid.innerHTML = folders.map(f => `<button type="button" class="lib-folder-card" data-rel="${esc(f.rel)}">
    <span class="lib-folder-icon"><svg><use href="#i-folder"/></svg></span>
    <span class="lib-folder-meta"><b>${esc(f.name)}</b><small>${f.video_count || 0} 个视频</small></span>
    <span class="lib-folder-arrow">›</span>
  </button>`).join("");
  grid.querySelectorAll(".lib-folder-card").forEach(b => b.addEventListener("click", () => pubLoadVideos(b.dataset.rel)));
}

function renderPubVideos() {
  const el = $("pubVideoGrid");
  const list = PUB.libVideos || [];
  const total = list.length;
  const pages = Math.max(1, Math.ceil(total / PUB.pageSize));
  if (PUB.page > pages) PUB.page = pages;
  if (!total) {
    const hasFolders = (PUB.libFolders || []).length > 0;
    el.innerHTML = `<div class="pub-tip">${hasFolders ? "当前文件夹没有直接视频，请点上方子文件夹进入查看。" : "这个文件夹还没有视频。请先在「批量混剪」中生成成片，或把视频放进视频库。"}</div>`;
    $("pubPager").innerHTML = "";
    $("pubLibSelInfo").textContent = `已选 ${PUB.selVideos.size} 个`;
    pubSwitchMode();
    return;
  }
  const start = (PUB.page - 1) * PUB.pageSize;
  const slice = list.slice(start, start + PUB.pageSize);
  el.innerHTML = slice.map(v => {
    const key = v.abs_path || v.path;
    PUB.videoNames[key] = v.name || v.file_name || (key.split(/[\\/]/).pop() || "").replace(/\.[^.]+$/, "");
    const sel = PUB.selVideos.has(key) ? " sel" : "";
    const thumb = v.thumb_url ? `<img src="${esc(v.thumb_url)}" alt="" loading="lazy">` : "";
    return `<div class="pub-video-card${sel}" data-vkey="${esc(key)}">
      <div class="pv-thumb">${thumb || `<svg width="30" height="30"><use href="#i-video"/></svg>`}</div>
      <div class="pv-meta">
        <div class="pv-name">${esc(v.name || v.file_name || "视频")}</div>
        <div class="pv-sub">${v.size_mb ? v.size_mb + "MB · " : ""}${esc(v.mtime || "")}</div>
      </div>
      <div class="pv-check">${sel ? "✓" : ""}</div>
    </div>`;
  }).join("");
  el.querySelectorAll(".pub-video-card").forEach(c => {
    c.onclick = () => {
      const key = c.dataset.vkey;
      if (PUB.selVideos.has(key)) PUB.selVideos.delete(key); else PUB.selVideos.add(key);
      renderPubVideos();
    };
  });
  renderPubPager(pages, total);
  $("pubLibSelInfo").textContent = `已选 ${PUB.selVideos.size} 个（可跨文件夹多选）`;
  pubSwitchMode();
}

function renderPubPager(pages, total) {
  const pager = $("pubPager");
  let html = `<button class="pg-btn" id="pubPgPrev" ${PUB.page <= 1 ? "disabled" : ""}>‹</button>`;
  const win = [];
  for (let i = 1; i <= pages; i++) {
    if (i === 1 || i === pages || Math.abs(i - PUB.page) <= 2) win.push(i);
  }
  let last = 0;
  for (const i of win) {
    if (i - last > 1) html += `<span class="pg-info">…</span>`;
    html += `<button class="pg-btn${i === PUB.page ? " on" : ""}" data-pg="${i}">${i}</button>`;
    last = i;
  }
  html += `<button class="pg-btn" id="pubPgNext" ${PUB.page >= pages ? "disabled" : ""}>›</button>`;
  html += `<span class="pg-info">共 ${total} 个视频</span>`;
  pager.innerHTML = html;
  pager.querySelectorAll("[data-pg]").forEach(b => {
    b.onclick = () => { PUB.page = Number(b.dataset.pg); renderPubVideos(); };
  });
  const prev = $("pubPgPrev"), next = $("pubPgNext");
  if (prev) prev.onclick = () => { if (PUB.page > 1) { PUB.page--; renderPubVideos(); } };
  if (next) next.onclick = () => { if (PUB.page < pages) { PUB.page++; renderPubVideos(); } };
}

function pubSelectAllPage() {
  const start = (PUB.page - 1) * PUB.pageSize;
  const slice = (PUB.libVideos || []).slice(start, start + PUB.pageSize);
  const pageKeys = slice.map(v => v.abs_path || v.path);
  const allSel = pageKeys.every(id => PUB.selVideos.has(id));
  if (allSel) pageKeys.forEach(id => PUB.selVideos.delete(id));
  else pageKeys.forEach(id => PUB.selVideos.add(id));
  renderPubVideos();
}

async function pubUploadLocal() {
  const input = $("pubLocalFile");
  const files = [...(input.files || [])];
  if (!files.length) return;
  const ok = [];
  for (const f of files) {
    const fd = new FormData();
    fd.append("file", f, f.name);
    try {
      const r = await fetch("/api/publish/local-upload", { method: "POST", body: fd });
      const d = await r.json();
      if (d.ok) ok.push({ rel: d.rel, name: d.name, size_mb: d.size_mb });
      else toast(`「${f.name}」${d.message || "上传失败"}`, true);
    } catch (e) { toast(`「${f.name}」上传失败`, true); }
  }
  PUB.localFiles = PUB.localFiles.concat(ok);
  input.value = "";
  renderPubLocal();
  pubSwitchMode();
  if (ok.length) toast(`已添加 ${ok.length} 个本地视频`);
}

function renderPubLocal() {
  const el = $("pubLocalList");
  if (!PUB.localFiles.length) {
    el.innerHTML = `<div class="pub-local-empty">尚未选择本地视频。</div>`;
    return;
  }
  el.innerHTML = PUB.localFiles.map((f, i) => `
    <div class="pub-local-item">
      <span class="pl-name">${esc(f.name)}</span>
      <span class="pl-size">${f.size_mb}MB</span>
      <button class="pl-del" title="移除" data-i="${i}">✕</button>
    </div>`).join("");
  el.querySelectorAll(".pl-del").forEach(b => {
    b.onclick = () => { PUB.localFiles.splice(Number(b.dataset.i), 1); renderPubLocal(); pubSwitchMode(); };
  });
}

function renderPubPlatforms() {
  const el = $("pubPlatformRow");
  el.innerHTML = PUB.platforms.map(p => {
    const sel = PUB.selPlatforms.has(p.key) ? " sel" : "";
    const beta = p.beta ? `<span class="pp-beta">新版</span>` : "";
    const a = PUB.acct[p.key] || {};
    const busy = PUB.busy[p.key];
    let stRow;
    if (busy) stRow = `<span class="pp-login-txt">登录中…</span>`;
    else if (a.logged_in) stRow = `<span class="pp-login-txt ok">已登录</span><button class="pp-logout" type="button" data-out="${esc(p.key)}">退出登录</button>`;
    else stRow = `<button class="pp-login" type="button" data-pk2="${esc(p.key)}">扫码登录</button>`;
    return `<div class="pub-platform-card${sel}" data-pk="${esc(p.key)}">
      <span class="pv-check${sel ? " on" : ""}">${sel ? "✓" : ""}</span>
      <div class="pp-name">${esc(p.name)}${beta}</div>
      <div class="pp-sub">标题 ≤ ${p.title_limit} 字 · 标签 ≤ ${p.tag_limit} 个</div>
      <div class="pp-st-row">${stRow}</div>
    </div>`;
  }).join("");
  el.querySelectorAll(".pub-platform-card").forEach(c => {
    c.onclick = () => {
      const pk = c.dataset.pk;
      if (PUB.selPlatforms.has(pk)) PUB.selPlatforms.delete(pk); else PUB.selPlatforms.add(pk);
      renderPubPlatforms();
    };
  });
  el.querySelectorAll(".pp-logout[data-out]").forEach(b => {
    b.onclick = async (ev) => {
      ev.stopPropagation();
      const pk = b.dataset.out;
      if (b.dataset.busy) return;
      b.dataset.busy = "1";
      b.textContent = "退出中…";
      try {
        const r = await fetch("/api/publish/logout", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ platform: pk }),
        });
        const d = await r.json();
        PUB.acct[pk] = { logged_in: false, checked: true };
        renderPubPlatforms();
        if (d && d.ok === false) toast(`${pubPlatName(pk)} 退出失败：${d.message || ""}`, true);
        else toast(`已退出 ${pubPlatName(pk)} 登录，可重新扫码换号`);
      } catch (e) {
        b.dataset.busy = "";
        b.textContent = "退出登录";
        toast("退出登录请求失败", true);
      }
    };
  });
  el.querySelectorAll(".pp-st").forEach(d => {
    d.onclick = (ev) => {
      ev.stopPropagation();
      const pk = d.dataset.pk;
      const a = PUB.acct[pk] || {};
      if (a.logged_in || PUB.busy[pk]) return;
      pubAcctLogin(pk);
    };
  });
  el.querySelectorAll(".pp-login[data-pk2]").forEach(b => {
    b.onclick = (ev) => {
      ev.stopPropagation();
      pubAcctLogin(b.dataset.pk2);
    };
  });
}

/* ---------- 账号托管（发布页内联状态） ---------- */
function pubPlatName(pk) {
  const p = PUB.platforms.find(x => x.key === pk);
  return p ? p.name : pk;
}

function pubRefreshAccts() {
  // 轻量拉取：refresh=0 读服务端持久缓存，进发布页秒显状态
  fetch("/api/publish/accounts?platforms=all")
    .then(r => r.json()).then(d => {
      const acc = d.accounts || {};
      PUB.acct = Object.assign({}, PUB.acct, acc);
      renderPubPlatforms();
    }).catch(() => {});
}

async function pubCheckOne(pk) {
  // 单平台真实检测（勾选/发布前调用），完成后刷新状态点
  if (PUB.busy[pk]) return;
  PUB.busy[pk] = true;
  renderPubPlatforms();
  try {
    const r = await fetch("/api/publish/accounts?platforms=" + pk + "&refresh=1");
    const d = await r.json();
    const acc = d.accounts || {};
    if (acc[pk]) PUB.acct[pk] = Object.assign({ checked: true }, acc[pk]);
  } catch (e) {
    PUB.acct[pk] = { logged_in: false, checked: true, error: "检测接口异常" };
  }
  PUB.busy[pk] = false;
  renderPubPlatforms();
}

function pubAcctDoLogin(platform) {
  // 真浏览器登录：弹窗位置直接开一个平台登录页窗口，用户就在页面里点击/输入/扫码
  return new Promise(resolve => {
    if (PUB.busy[platform]) { resolve(false); return; }
    PUB.busy[platform] = true;
    renderPubPlatforms();
    const mask = $("pubLoginMask");
    const img = $("pubLoginImg");
    const loading = $("pubLoginLoading");
    const tip = $("pubLoginTip");
    const screen = mask.querySelector(".pub-login-screen");
    $("pubLoginTitle").textContent = `登录 · ${pubPlatName(platform)}`;
    tip.textContent = "正在打开登录页…";
    tip.classList.remove("warn");
    screen.style.display = "";
    mask.classList.remove("hidden");
    document.body.classList.add("pub-modal-open");
    loading.classList.remove("hidden");
    img.style.opacity = "0.55";
    img.onclick = null;
    let stopped = false;
    const stop = (ok, name) => {
      if (stopped) return;
      stopped = true;
      mask.classList.add("hidden");
      document.body.classList.remove("pub-modal-open");
      PUB.busy[platform] = false;
      if (ok) PUB.acct[platform] = { logged_in: true, name: name || "", checked: true };
      else if (!(PUB.acct[platform] && PUB.acct[platform].logged_in))
        PUB.acct[platform] = { logged_in: false, checked: true, error: "登录已取消" };
      renderPubPlatforms();
      resolve(!!ok);
    };
    const onCancel = () => {
      fetch("/api/publish/login/stop", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ platform }),
      }).catch(() => {});
      stop(false);
    };
    $("pubLoginCancel").onclick = onCancel;
    $("pubLoginX").onclick = onCancel;
    fetch("/api/publish/login/start", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ platform }),
    }).then(r => r.json()).then(d => {
      if (!d.ok) { stop(false); toast(`打开登录页面失败：${d.message || ""}`, true); return; }
      if (d.real) {
        // 真实浏览器窗口：不再截图，也不再往 HTML 里塞输入框
        loading.classList.add("hidden");
        screen.style.display = "none";
        tip.textContent = "登录页已在上方窗口打开：直接在里面点输入框、打字、扫码。登录成功后窗口自动关闭。";
        const pollState = async () => {
          if (stopped) return;
          try {
            const r2 = await fetch("/api/publish/login/state?platform=" + platform);
            const s = await r2.json();
            if (stopped) return;
            if (s.status === "ok") { toast(`「${pubPlatName(platform)}」登录成功`); stop(true); return; }
            if (s.status === "sync_failed") {
              tip.textContent = "登录成功，但写入登录状态失败：" + (s.message || "请重试");
              tip.classList.add("warn");
              stop(false); return;
            }
            if (s.status === "closed" || s.status === "cancelled") {
              tip.textContent = "登录窗口已关闭，没有检测到登录成功。";
              tip.classList.add("warn");
              stop(false); return;
            }
            if (s.status === "syncing") tip.textContent = "登录成功，正在保存登录状态…";
            setTimeout(pollState, 1000);
          } catch (e) { if (!stopped) setTimeout(pollState, 1500); }
        };
        pollState();
        return;
      }
      // 浏览器调试模式 / 其它平台：沿用截图方案兜底
      const poll = async () => {
        if (stopped) return;
        try {
          const r2 = await fetch("/api/publish/login/screen?platform=" + platform);
          const d2 = await r2.json();
          if (stopped) return;
          if (d2.logged_in) { toast(`「${pubPlatName(platform)}」登录成功`); stop(true, d2.name); return; }
          if (d2.img) {
            screen.style.display = "";
            const src = "data:" + (d2.img_mime || "image/jpeg") + ";base64," + d2.img;
            if (img.src !== src) img.src = src;
            loading.classList.add("hidden");
            img.style.opacity = "1";
            const tip = $("pubLoginTip");
            if (d2.notice) { tip.textContent = d2.notice; tip.classList.add("warn"); }
            else {
              tip.textContent = "这是平台完整的登录页面：扫码、手机号、账号密码都能用。点画面可直接操作。";
              tip.classList.remove("warn");
            }
            img.onclick = (ev) => {
              const rect = img.getBoundingClientRect();
              const vw = d2.vw || 1280, vh = d2.vh || 800;
              const scale = Math.min(rect.width / vw, rect.height / vh);
              const dw = vw * scale, dh = vh * scale;
              const ox = rect.left + (rect.width - dw) / 2;
              const oy = rect.top + (rect.height - dh) / 2;
              const x = (ev.clientX - ox) / dw * vw;
              const y = (ev.clientY - oy) / dh * vh;
              if (x < 0 || y < 0 || x > vw || y > vh) return;
              fetch("/api/publish/login/click", {
                method: "POST", headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ platform, x: Math.round(x), y: Math.round(y) }),
              }).catch(() => {});
              setTimeout(() => poll && poll(), 900);
            };
          } else if (d2.qr) {
            screen.style.display = "";
            img.src = d2.qr;
            loading.classList.add("hidden");
            img.style.opacity = "1";
            img.onclick = null;
          } else if (d2.error) { toast(d2.error, true); stop(false); return; }
          else if (d2.message) {
            if (/加载中|会话不存在/.test(d2.message)) { setTimeout(poll, 2500); return; }
            toast(d2.message, true); stop(false); return;
          }
          setTimeout(poll, 2500);
        } catch (e) { if (!stopped) setTimeout(poll, 3000); }
      };
      poll();
    }).catch(() => { stop(false); toast("打开登录页面失败", true); });
  });
}

function pubAcctLogin(platform) {
  toast(`请在软件内弹窗中完成「${pubPlatName(platform)}」扫码登录…`);
  pubAcctDoLogin(platform);
}

async function pubStart() {
  if (!PUB.selPlatforms.size) { toast("请至少勾选一个平台", true); return; }
  if (!PUB.selVideos.size && !PUB.localFiles.length) { toast("请先勾选视频库视频或添加本地视频", true); return; }
  // 直接建任务入队：账号校验交给后端在后台完成，不在这一步弹任何登录窗口
  // 只有存在进行中的任务时才不重复建单（已完成/失败的任务不影响新一轮）
  const active = (PUB.tasks || []).some(t => ["queued", "scanning", "waiting_confirm", "publishing"].includes(t.status));
  if (!active && !(await pubCreateTasks())) return;
  try {
    const r = await fetch("/api/publish/start", { method: "POST" });
    const d = await r.json();
    if (d.ok) { toast("已开始发布，正在后台处理任务队列…"); await pubLoadTasks(); }
  } catch (e) { toast("启动发布失败", true); }
}

async function pubCreateTasks(scheduledAt) {
  const hasLib = PUB.selVideos.size > 0;
  const hasLocal = PUB.localFiles.length > 0;
  if (!hasLib && !hasLocal) { toast("请先勾选视频库视频或添加本地视频", true); return false; }
  if (!PUB.selPlatforms.size) { toast("请至少勾选一个平台", true); return false; }
  const batch = PUB.batchMode;
  let title = batch ? "" : $("pubTitle").value.trim();
  let desc = batch ? PUB.batchTopics.map(t => "#" + t).join(" ") : $("pubDesc").value.trim();
  const body = {
    video_ids: [],
    local_files: [
      ...[...PUB.selVideos].map(p => ({ rel: p, name: (p.split(/[\\/]/).pop() || "").replace(/\.[^.]+$/, "") })),
      ...PUB.localFiles.map(f => ({ rel: f.rel, name: f.name })),
    ],
    platforms: [...PUB.selPlatforms],
    title: title,
    desc,
    tags: PUB.tags,
  };
  if (scheduledAt) body.scheduled_at = Math.floor(Number(scheduledAt) / 1000);
  try {
    const r = await fetch("/api/publish/tasks", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const d = await r.json();
    if (!d.ok) { toast(d.message || "创建任务失败", true); return false; }
    const vcount = PUB.selVideos.size + PUB.localFiles.length;
    if (vcount >= 2) {
      toast(scheduledAt ? `已创建 1 个批量定时任务（${vcount} 个视频）` : `已创建 1 个批量任务（${vcount} 个视频）`);
    } else {
      toast(scheduledAt ? `已创建 ${d.count} 个定时发布任务` : `已创建 ${d.count} 个发布任务`);
    }
    await pubLoadTasks();
    return true;
  } catch (e) { toast("创建任务失败", true); return false; }
}

function pubPad2(n) { return String(n).padStart(2, "0"); }

function pubFmtMoment(ts) {
  const d = new Date(Number(ts) * 1000);
  if (isNaN(d.getTime())) return "--";
  return `${d.getFullYear()}/${pubPad2(d.getMonth() + 1)}/${pubPad2(d.getDate())} ${pubPad2(d.getHours())}:${pubPad2(d.getMinutes())}:${pubPad2(d.getSeconds())}`;
}

function pubSetSchedMoment(ts) {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return;
  $("pubSchedDate").value = `${d.getFullYear()}-${pubPad2(d.getMonth() + 1)}-${pubPad2(d.getDate())}`;
  $("pubSchedTime").value = `${pubPad2(d.getHours())}:${pubPad2(d.getMinutes())}`;
}

function pubReadSchedMoment() {
  const date = $("pubSchedDate").value, time = $("pubSchedTime").value;
  if (!date || !time) return 0;
  const dt = new Date(`${date}T${time}:00`);
  return isNaN(dt.getTime()) ? 0 : dt.getTime();
}

function pubUpdateSchedPreview() {
  const at = pubReadSchedMoment();
  const el = $("pubSchedPreview");
  if (!el) return;
  if (!at) { el.textContent = "选择一个未来时间"; el.style.color = "#31557c"; return; }
  const diff = at - Date.now();
  if (diff <= 0) { el.textContent = "这个时间已经过去，请重新选择"; el.style.color = "#be123c"; return; }
  const mins = Math.max(1, Math.round(diff / 60000));
  const rel = mins >= 60 ? `${Math.floor(mins / 60)} 小时 ${mins % 60} 分钟后` : `${mins} 分钟后`;
  el.textContent = `将在 ${pubFmtMoment(at / 1000)} 自动发布 · ${rel}`;
  el.style.color = "#31557c";
}

function pubOpenSchedule() {
  const vcount = pubSelCount();
  const pcount = PUB.selPlatforms.size;
  const total = vcount && pcount ? vcount * pcount : 0;
  const pnames = [...PUB.selPlatforms].map(pubPlatName).join("、");
  const summary = total
    ? (vcount >= 2
      ? `将为 <b>${vcount}</b> 个视频 × <b>${pcount}</b> 个平台创建 <b>1</b> 个批量定时任务<br><span style="color:#7c8ea5">${esc(pnames)}</span>`
      : `将为 <b>${vcount}</b> 个视频 × <b>${pcount}</b> 个平台创建 <b>${total}</b> 条定时任务<br><span style="color:#7c8ea5">${esc(pnames)}</span>`)
    : `<span style="color:#be123c">还没有选好视频或平台，请先勾选后再创建定时任务。</span>`;
  $("pubSchedSummary").innerHTML = summary;
  pubSetSchedMoment(Date.now() + 10 * 60000);
  pubUpdateSchedPreview();
  $("pubScheduleMask").classList.remove("hidden");
}

function pubCloseSchedule() {
  $("pubScheduleMask").classList.add("hidden");
}

async function pubConfirmSchedule() {
  if (!PUB.selPlatforms.size) { toast("请至少勾选一个平台", true); return; }
  if (!PUB.selVideos.size && !PUB.localFiles.length) { toast("请先勾选视频库视频或添加本地视频", true); return; }
  const at = pubReadSchedMoment();
  if (!at) { toast("请选择定时发布时间", true); return; }
  if (at < Date.now() + 60 * 1000) { toast("定时发布时间至少要在 1 分钟以后", true); return; }
  const ok = await pubCreateTasks(at);
  if (!ok) return;
  pubCloseSchedule();
  try {
    await fetch("/api/publish/start", { method: "POST" });
    await pubLoadTasks();
    toast(`定时任务已创建，将在 ${pubFmtMoment(at / 1000)} 自动发布`);
  } catch (e) {
    toast("定时任务已创建，但启动调度失败，请保持软件打开并重试", true);
  }
}

async function pubClearDone() {
  try {
    await fetch("/api/publish/clear-done", { method: "POST" });
    await pubLoadTasks();
  } catch (e) { /* ignore */ }
}

async function pubLoadTasks() {
  try {
    const r = await fetch("/api/publish/tasks");
    const d = await r.json();
    PUB.tasks = d.tasks || [];
    PUB.stageMap = d.stage_map || {};
    renderPubTasks();
  } catch (e) { /* 服务重启期间忽略 */ }
}

function pubStageText(s) {
  return PUB.stageMap[s] || s || "";
}

function pubTaskGroups(tasks) {
  const map = new Map(), groups = [];
  (tasks || []).forEach(t => {
    const key = t.batch_id || ("single:" + t.id);
    let g = map.get(key);
    if (!g) {
      g = { id: t.batch_id || t.id, batch: !!t.batch_id, items: [] };
      map.set(key, g);
      groups.push(g);
    }
    g.items.push(t);
  });
  groups.forEach(g => {
    const items = g.items;
    const sts = items.map(x => x.status || "queued");
    const done = items.filter(x => x.status === "done").length;
    g.videos = [...new Set(items.map(x => x.video_name || "").filter(Boolean))];
    g.platforms = [...new Set(items.map(x => x.platform_name || x.platform || "").filter(Boolean))];
    g.done = done;
    g.total = items.length;
    const active = sts.some(s => ["queued", "scanning", "publishing", "waiting_scan", "waiting_confirm"].includes(s));
    if (sts.every(s => s === "scheduled")) {
      g.status = "scheduled"; g.stage = "定时发布";
    } else if (active) {
      if (sts.some(s => s === "publishing" || s === "scanning")) {
        g.status = "publishing"; g.stage = done ? `发布中 ${done}/${items.length}` : "发布中";
      } else if (sts.some(s => s === "waiting_scan")) {
        g.status = "waiting_scan"; g.stage = "等待登录";
      } else if (sts.some(s => s === "waiting_confirm")) {
        g.status = "waiting_confirm"; g.stage = "等待账号确认";
      } else {
        g.status = "queued"; g.stage = "排队中";
      }
    } else if (sts.every(s => s === "done")) {
      g.status = "done"; g.stage = "已发布";
    } else if (sts.every(s => s === "error")) {
      g.status = "error"; g.stage = "失败";
    } else if (sts.every(s => s === "cancelled")) {
      g.status = "cancelled"; g.stage = "已取消";
    } else if (sts.every(s => s === "missed")) {
      g.status = "missed"; g.stage = "已错过定时";
    } else {
      g.status = "partial"; g.stage = `部分完成 ${done}/${items.length}`;
    }
    g.account = (items.find(x => x.account) || {}).account || "";
    g.scheduled_at = (items.find(x => x.scheduled_at) || {}).scheduled_at || 0;
    g.title = items[0].title || "";
    g.error = [...new Set(items.map(x => x.error).filter(Boolean))].join("；");
  });
  return groups;
}

function renderPubTasks() {
  const el = $("pubTaskList");
  const groups = pubTaskGroups(PUB.tasks);
  PUB.taskGroups = groups;
  $("pubTaskCount").textContent = `（${groups.length} 条）`;
  if (!groups.length) {
    el.innerHTML = `<div class="pub-task-empty">暂无发布任务。勾选视频和平台，填好标题标签后点“创建发布任务”。</div>`;
    return;
  }
  el.innerHTML = groups.map(g => {
    const st = g.status || "queued";
    const stage = g.stage || pubStageText(st);
    const act = pubTaskActions(g);
    const name = g.batch
      ? `批量任务 · ${g.videos.length} 个视频 · ${g.platforms.length} 个平台`
      : `${esc((g.items[0] || {}).platform_name || "")} · ${esc((g.items[0] || {}).video_name || "")}`;
    const sched = g.scheduled_at ? pubFmtMoment(g.scheduled_at) : "";
    const schedLine = sched && st === "scheduled"
      ? `<div class="pub-task-sched">定时 ${esc(sched)} 自动发布 <span class="soft">· 软件需保持打开</span></div>`
      : (sched && st === "missed"
        ? `<div class="pub-task-sched">原定 ${esc(sched)} <span class="soft">· 未执行</span></div>`
        : "");
    const meta = g.batch
      ? `<div class="pub-batch-line">视频：${g.videos.map(esc).join("、")}</div>
         <div class="pub-batch-line">平台：${g.platforms.map(esc).join("、")}</div>`
      : "";
    const acc = !g.batch && g.account ? `当前账号：<b style="color:#1b2738">${esc(g.account)}</b>` : "";
    const err = g.error ? `<span style="color:#be123c">${esc(g.error)}</span>` : "";
    return `<div class="pub-task-item ${g.batch ? "batch " : ""}${esc(st)}">
      <div class="pub-task-head">
        <div class="pub-task-name">${name}</div>
        <span class="pub-status ${esc(st)}">${esc(stage)}</span>
      </div>
      ${schedLine}${meta}
      <div class="pub-task-foot">
        <span>${acc ? acc : (g.batch ? "" : esc(g.title || ""))}</span>
        <span>${err || ""}</span>
      </div>
      <div class="pub-task-actions">${act}</div>
    </div>`;
  }).join("");
  el.querySelectorAll("[data-pub-act]").forEach(b => {
    const gid = b.dataset.gid;
    b.onclick = async () => {
      if (b.dataset.pubAct === "delete") {
        await fetch("/api/publish/tasks/delete", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: gid }),
        });
      } else {
        await pubPost(`/api/publish/tasks/${gid}/${b.dataset.pubAct}`);
      }
      await pubLoadTasks();
    };
  });
}

function pubTaskActions(g) {
  const st = g.status || "queued";
  const del = `<button class="btn secondary" data-pub-act="delete" data-gid="${esc(g.id)}">删除任务</button>`;
  const one = g.items && g.items.length === 1 ? g.items[0] : null;
  if (!g.batch && st === "waiting_scan" && one) {
    return `<button class="btn primary" data-pub-act="rescan" data-gid="${esc(one.id)}">已完成登录</button>${del}`;
  }
  return del;
}

async function pubPost(url) {
  try { await fetch(url, { method: "POST" }); } catch (e) { toast("操作失败", true); }
}

/* ---------------- 软件更新 ---------------- */
const UPD = { version: "", url: "", auto: true, latest: "", poll: null, phase: "idle" };

async function updFetch(url, body) {
  try {
    const r = await fetch(url, body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : {});
    return await r.json();
  } catch (e) {
    return { ok: false, error: "无法连接本地服务" };
  }
}

function updBytes(n) {
  n = Number(n) || 0;
  if (!n) return "未知";
  const mb = n / 1048576;
  return mb >= 1 ? mb.toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
}

function updOpen() { $("modalUpdate").classList.remove("hidden"); }
function updClose() {
  $("modalUpdate").classList.add("hidden");
  updStopPoll();
}
function updStopPoll() { if (UPD.poll) { clearInterval(UPD.poll); UPD.poll = null; } }
function updRender(html, foot) {
  $("updBody").innerHTML = html;
  $("updFoot").innerHTML = foot || "";
}

function updShowCheck() {
  updRender(`<div class="upd-center"><div class="upd-spin"></div><p>正在检查新版本…</p></div>`);
}
function updShowLatest(d) {
  const t = d.checked_at ? new Date(d.checked_at * 1000).toLocaleString() : "";
  updRender(`<div class="upd-center"><div class="upd-big">已是最新版本</div>
    <p class="upd-sub">当前 v${esc(d.current)}${t ? " · 检查于 " + esc(t) : ""}</p></div>`,
    `<button class="btn secondary" id="updRetry">重新检查</button><button class="btn primary" data-upd-close="1">关闭</button>`);
}
function updShowAvailable(d) {
  UPD.latest = d.latest;
  updRender(`
    <div class="upd-row"><span>当前版本</span><b>v${esc(d.current)}</b></div>
    <div class="upd-row"><span>最新版本</span><b class="upd-new">v${esc(d.latest)}${d.mandatory ? '<i class="upd-tag">强制</i>' : ""}</b></div>
    <div class="upd-row"><span>更新包大小</span><b>${updBytes(d.size)}</b></div>
    ${d.release_date ? `<div class="upd-row"><span>发布时间</span><b>${esc(d.release_date)}</b></div>` : ""}
    ${d.notes ? `<div class="upd-notes">${esc(d.notes)}</div>` : ""}
    <p class="upd-warn">更新只替换程序本体的功能文件，本地视频库、音色、自定义封面、模板与任务记录不会被覆盖。</p>`,
    `<button class="btn secondary" data-upd-close="1">稍后</button><button class="btn primary" id="updStart">立即更新</button>`);
}
function updShowDownload(st) {
  const pct = Math.max(0, Math.min(99, st.percent || 0));
  updRender(`<div class="upd-center"><div class="upd-big">正在下载更新包</div>
    <p class="upd-sub">v${esc(st.latest || UPD.latest)} · ${updBytes(st.size)}</p>
    <div class="upd-bar"><i style="width:${pct}%"></i></div>
    <p class="upd-sub">${pct}% · ${updBytes(st.downloaded)} / ${updBytes(st.size)}${st.speed ? " · " + updBytes(st.speed) + "/s" : ""}</p></div>`,
    `<button class="btn secondary" id="updCancel">取消下载</button>`);
}
function updShowVerifying() {
  updRender(`<div class="upd-center"><div class="upd-spin"></div><div class="upd-big">正在校验文件完整性</div><p class="upd-sub">校验不通过会自动删除并提示重试</p></div>`);
}
function updShowReady(st) {
  updRender(`<div class="upd-center"><div class="upd-big">更新包已下载并校验通过</div>
    <p class="upd-sub">v${esc(st.latest || UPD.latest)} · ${updBytes(st.size)}</p>
    <p class="upd-warn">点「立即重启安装」后软件会关闭并自动替换，重启后即新版本；本地视频、音色、自定义封面、任务记录不受影响。</p></div>`,
    `<button class="btn secondary" data-upd-close="1">稍后重启</button><button class="btn primary" id="updApply">立即重启安装</button>`);
}
function updShowApplying() {
  updRender(`<div class="upd-center"><div class="upd-spin"></div><div class="upd-big">正在替换程序并重启</div>
    <p class="upd-sub">窗口会自动关闭，请等几秒；若没有自动打开，请手动启动软件。</p></div>`);
}
function updShowError(msg) {
  updRender(`<div class="upd-center"><div class="upd-big upd-err">更新未完成</div><p class="upd-sub">${esc(msg || "未知错误")}</p></div>`,
    `<button class="btn primary" id="updRetry">重试</button><button class="btn secondary" data-upd-close="1">关闭</button>`);
}

async function updCheck(silent) {
  if (!UPD.url) {
    if (!silent) {
      updOpen();
      updShowError("还没有配置更新源：请到「设置 → 软件更新」填写 version.json 地址。");
    }
    return;
  }
  if (!silent) { updOpen(); updShowCheck(); }
  const d = await updFetch("/api/update/check", {});
  if (!d.ok) {
    if (!silent) updShowError(d.error);
    return;
  }
  updSetDot(d.has_update, d.mandatory);
  if (!silent) {
    if (d.has_update) updShowAvailable(d);
    else updShowLatest(d);
  }
}

function updSetDot(has, mandatory) {
  const dot = $("updDot");
  const btn = $("btnCheckUpdate");
  if (!dot) return;
  dot.classList.toggle("hidden", !has);
  dot.classList.toggle("amber", has && !mandatory);
  dot.classList.toggle("red", has && !!mandatory);
  if (btn) btn.classList.toggle("has-update", !!has);
}

async function updProbe() {
  if (!UPD.url) return;
  const d = await updFetch("/api/update/probe");
  if (d.ok) updSetDot(d.has_update, d.mandatory);
}

async function updStart() {
  const d = await updFetch("/api/update/download", {
    url: "", latest: UPD.latest,
  });
  if (!d.ok) { updShowError(d.error); return; }
  updShowDownload({ latest: UPD.latest, size: 0, downloaded: 0, percent: 0 });
  updStopPoll();
  UPD.poll = setInterval(async () => {
    const st = await updFetch("/api/update/progress");
    if (!st.ok) return;
    UPD.phase = st.phase;
    if (st.phase === "downloading") updShowDownload(st);
    else if (st.phase === "verifying") updShowVerifying();
    else if (st.phase === "ready") { updStopPoll(); updShowReady(st); }
    else if (st.phase === "failed") { updStopPoll(); updShowError(st.error); }
    else if (st.phase === "applying") { updStopPoll(); updShowApplying(); }
  }, 500);
}

async function updApply() {
  const d = await updFetch("/api/update/apply", {});
  if (!d.ok) { updShowError(d.error); return; }
  updShowApplying();
}

async function updCancel() {
  await updFetch("/api/update/cancel", {});
  updStopPoll();
  updShowError("已取消下载");
}

async function updSyncSource() {
  // 只有停在设置页时才以输入框为准，避免其它页点击顶栏按钮把已保存的地址清空
  if (typeof S === "undefined" || !S || S.tab !== "settings") return;
  const u = $("setUpdateUrl");
  const a = $("setUpdateAuto");
  const url = u ? u.value.trim() : "";
  const auto = a ? a.checked : true;
  if (url === UPD.url && auto === UPD.auto) return;
  UPD.url = url;
  UPD.auto = auto;
  try {
    await fetch("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ update_url: url, update_auto: auto }),
    });
    if (typeof S !== "undefined" && S.cfg) {
      S.cfg.update_url = url;
      S.cfg.update_auto = auto;
    }
  } catch (e) {}
}

async function refreshAsrStatus() {
  const badge = $("asrBadge"), info = $("asrInfo");
  if (!badge || !info) return;
  try {
    const d = await api("/api/asr/status");
    const a = (d && d.asr) || {};
    if (a.ok) {
      badge.textContent = "已就绪";
      badge.style.color = "#1f9d55";
      info.textContent = "本机离线模型已加载：" + (a.model_dir || "models/asr") + "；识别不联网、不消耗云端算力。";
    } else {
      badge.textContent = "未就绪";
      badge.style.color = "#c0392b";
      info.textContent = "本机模型不完整：" + (a.model_dir || "未找到 models/asr") + "；可继续用云端 fun-asr，或补齐模型文件。";
    }
  } catch (e) {
    badge.textContent = "检测失败";
    badge.style.color = "#c0392b";
    info.textContent = e.message || "无法读取本地字幕状态";
  }
}

async function testLocalAsr() {
  const note = $("asrNote");
  if (note) note.textContent = "识别中…";
  try {
    const d = await api("/api/asr/test", { method: "POST" });
    if (note) note.textContent = "识别成功：" + (d.text || "（空）");
    toast("本地字幕识别成功");
    refreshAsrStatus();
  } catch (e) {
    if (note) note.textContent = e.message || "识别失败";
  }
}

function initAsr() {
  const btn = $("btnAsrTest");
  if (btn) btn.addEventListener("click", testLocalAsr);
  refreshAsrStatus();
}

function initUpdate() {
  // 顶栏 / 设置页入口
  const bind = (el) => el && el.addEventListener("click", async () => {
    await updSyncSource();
    updCheck(false);
  });
  bind($("btnCheckUpdate"));
  bind($("btnCheckUpdate2"));

  // 面板内按钮（innerHTML 每次重建，用事件委托）
  const modal = $("modalUpdate");
  if (modal) {
    modal.addEventListener("click", (ev) => {
      const t = ev.target.closest("button");
      if (!t) return;
      if (t.dataset.updClose) { updClose(); return; }
      if (t.id === "updStart") { updStart(); return; }
      if (t.id === "updApply") { updApply(); return; }
      if (t.id === "updCancel") { updCancel(); return; }
      if (t.id === "updRetry") { updSyncSource().then(() => updCheck(false)); return; }
    });
  }

  updFetch("/api/version").then((v) => {
    if (!v || !v.version) return;
    UPD.version = v.version;
    UPD.url = v.update_url || "";
    UPD.auto = v.auto !== false;
    if ($("updVerBadge")) $("updVerBadge").textContent = "v" + v.version;
    if ($("btnCheckUpdate")) $("btnCheckUpdate").title = "当前 v" + v.version + " · 检查更新";
    if ($("setUpdateUrl")) $("setUpdateUrl").value = v.update_url || "";
    if ($("setUpdateAuto")) $("setUpdateAuto").checked = v.auto !== false;
    if (typeof S !== "undefined" && S.cfg) {
      S.cfg.update_url = v.update_url || "";
      S.cfg.update_auto = v.auto !== false;
    }
    // 上次替换结果
    updFetch("/api/update/last").then((r) => {
      if (r && r.has) toast(r.ok ? "已更新到新版本，数据已保留" : "上次更新失败，已自动回滚", !r.ok);
    });
    // 启动静默探测（有新版亮黄点，不打扰）
    if (UPD.auto && UPD.url) setTimeout(updProbe, 8000);
    // 每 6 小时静默探测
    setInterval(() => { if (UPD.auto) updProbe(); }, 6 * 3600 * 1000);
  });
}

/* ---------------- 启动 ---------------- */
/* ================= 数据看板（管理员侧） ================= */
S.dashDays = 30;

function dashboardOnEnter() {
  dashLoad();
}

function fmtNum(n) {
  const v = Number(n || 0);
  if (Math.abs(v) >= 10000) return (v / 10000).toFixed(v >= 100000 ? 0 : 1) + " 万";
  return String(v);
}

function fmtHoursVal(h) {
  const v = Number(h || 0);
  if (v >= 1000) return Math.round(v).toLocaleString() + " 小时";
  return v.toFixed(1) + " 小时";
}

function dashBarChart(items, valueKey, tip, cls) {
  const vals = items.map((i) => Number(i[valueKey] || 0));
  const max = Math.max(1, ...vals);
  const bars = items.map((i) => {
    const v = Number(i[valueKey] || 0);
    const h = v > 0 ? Math.max(2, Math.round((v / max) * 100)) : 0;
    return `<div class="dash-bar ${cls || ""}" style="height:${h}%" title="${esc(i.day)} · ${esc(tip(v, i))}"></div>`;
  }).join("");
  const first = (items[0] || {}).day || "";
  const last = (items[items.length - 1] || {}).day || "";
  return `<div class="dash-bars-inner">${bars}</div>
    <div class="dash-bar-axis"><span>${esc(first)}</span><span>${esc(last)}</span></div>`;
}

function dashRow(label, value, sub, bad) {
  return `<div class="dash-row"><span class="dash-row-lbl">${esc(label)}</span>
    <b class="${bad ? "bad" : ""}">${value}</b>${sub ? `<i>${esc(sub)}</i>` : ""}</div>`;
}

async function dashLoad() {
  const kpis = $("dashKpis");
  if (!kpis) return;
  const box = $("dashRange");
  if (box) box.querySelectorAll("button").forEach((b) => b.classList.toggle("active", Number(b.dataset.days) === Number(S.dashDays)));
  kpis.innerHTML = `<div class="dash-loading">正在汇总使用数据…</div>`;
  const inc = $("dashIncludeAdmin") && $("dashIncludeAdmin").checked ? "1" : "0";
  let d;
  try {
    d = await api(`/api/admin/dashboard?days=${S.dashDays}&include_admin=${inc}`);
  } catch (e) {
    kpis.innerHTML = `<div class="dash-error">${esc(e.message || "看板数据读取失败")}<br>
      <span class="help">看板数据来自授权服务；请先在「订单管理 → 授权服务连接」配置地址与管理员令牌。</span></div>`;
    ["dashRevChart", "dashRevMix", "dashUseChart", "dashUseStats", "dashUserStats", "dashFeatures",
      "dashHours", "dashOps"].forEach((id) => { if ($(id)) $(id).innerHTML = ""; });
    if ($("dashTopBody")) $("dashTopBody").innerHTML = `<tr><td colspan="7" class="orders-empty">暂无数据</td></tr>`;
    return;
  }
  const rv = d.revenue || {}, us = d.users || {}, ug = d.usage || {}, lc = d.licenses || {}, op = d.ops || {};

  kpis.innerHTML = `
    <div class="dash-kpi hero"><small>累计营收</small><b>${money(rv.total * 100)}</b><i>已支付 ${rv.paid_orders || 0} 单 · 客单价 ${money((rv.avg_price || 0) * 100)}</i></div>
    <div class="dash-kpi"><small>本月营收</small><b>${money(rv.month * 100)}</b><i>今日 ${money(rv.today * 100)}</i></div>
    <div class="dash-kpi"><small>累计使用时长</small><b>${fmtHoursVal(ug.total_hours)}</b><i>人均日均 ${(ug.avg_hour_per_user || 0).toFixed(2)} 小时</i></div>
    <div class="dash-kpi"><small>今日使用时长</small><b>${fmtHoursVal(ug.today_hours)}</b><i>本周 ${fmtHoursVal(ug.week_hours)}</i></div>
    <div class="dash-kpi"><small>累计用户</small><b>${fmtNum(us.total)}</b><i>付费 ${us.paid || 0} · 付费率 ${us.pay_rate || 0}%</i></div>
    <div class="dash-kpi"><small>今日活跃</small><b>${fmtNum(us.active_today)}</b><i>今日活跃率 ${us.active_rate_today || 0}% · 近7天 ${us.active_7d || 0}</i></div>
    <div class="dash-kpi"><small>今日新增</small><b>${fmtNum(us.new_today)}</b><i>区间新增 ${us.new_range || 0}</i></div>
    <div class="dash-kpi"><small>待处理</small><b>${fmtNum((op.feedback_new || 0) + (rv.pending_orders || 0))}</b><i>待付款 ${rv.pending_orders || 0} · 建议 ${op.feedback_new || 0}</i></div>`;

  if ($("dashStamp")) $("dashStamp").textContent = "更新于 " + (d.generated_at || "");
  if ($("dashRevSum")) $("dashRevSum").textContent = "区间合计 " + money((rv.series || []).reduce((s, i) => s + Number(i.fen || 0), 0) * 100);

  if ($("dashRevChart")) {
    $("dashRevChart").innerHTML = dashBarChart(rv.series || [], "fen",
      (v) => money(v * 100), "rev");
  }
  if ($("dashRevMix")) {
    const editionName = { free: "免费版", pro: "进阶版", ent: "企业版", personal: "进阶版", team: "企业版" };
    const planName = { free: "免费版", "1y": "1 年", "3y": "3 年", life: "永久版", voice_month: "声音克隆月包" };
    const eItems = (rv.by_edition || []).map((x) => dashRow(editionName[x.key] || x.key || "未标记", money(x.amount * 100), `${x.orders} 单`));
    const pItems = (rv.by_plan || []).map((x) => dashRow(planName[x.key] || x.key || "未标记", money(x.amount * 100), `${x.orders} 单`));
    $("dashRevMix").innerHTML = (eItems.join("") || "") + `<div class="dash-split"></div>` + (pItems.join("") || "") +
      `<div class="dash-split"></div>` +
      dashRow("待付款订单", `${rv.pending_orders || 0} 单`, "") +
      dashRow("退款 / 关闭", `${rv.refund_orders || 0} 单`, "");
  }

  if ($("dashUseChart")) {
    $("dashUseChart").innerHTML = dashBarChart(ug.series || [], "hours", (v) => fmtHoursVal(v), "use");
  }
  if ($("dashUseStats")) {
    $("dashUseStats").innerHTML =
      dashRow("累计使用时长", fmtHoursVal(ug.total_hours), "") +
      dashRow("今日 / 本周", `${fmtHoursVal(ug.today_hours)} / ${fmtHoursVal(ug.week_hours)}`, "") +
      dashRow("本月 / 区间", `${fmtHoursVal(ug.month_hours)} / ${fmtHoursVal(ug.range_hours)}`, "") +
      dashRow("人均日使用", `${(ug.avg_hour_per_user || 0).toFixed(2)} 小时`, "") +
      dashRow("平均单次会话", `${ug.avg_session_min || 0} 分钟`, "") +
      dashRow("会话 / 启动", `${ug.sessions || 0} / ${ug.opens || 0}`, "") +
      dashRow("混剪任务", `${ug.mix_tasks || 0} 次`, `发布 ${ug.publish_tasks || 0} 次`) +
      dashRow("发布成功率", `${ug.publish_rate || 0}%`, `成功 ${ug.publish_ok || 0}`, (ug.publish_rate || 0) < 60);
  }

  if ($("dashUserStats")) {
    $("dashUserStats").innerHTML =
      dashRow("累计用户", fmtNum(us.total), "") +
      dashRow("付费 / 未付费", `${us.paid || 0} / ${us.free || 0}`, `付费率 ${us.pay_rate || 0}%`) +
      dashRow("今日活跃 / 活跃率", `${us.active_today || 0} / ${us.active_rate_today || 0}%`, "") +
      dashRow("近 7 天活跃", String(us.active_7d || 0), `区间 ${us.active_range || 0}`) +
      dashRow("次日留存", `${us.retention_d1 || 0}%`, `样本 ${us.cohort_d1 || 0}`) +
      dashRow("7 日留存", `${us.retention_d7 || 0}%`, `样本 ${us.cohort_d7 || 0}`) +
      dashRow("30 日留存", `${us.retention_d30 || 0}%`, `样本 ${us.cohort_d30 || 0}`);
  }

  if ($("dashFeatures")) {
    const feats = d.features || [];
    const max = Math.max(1, ...feats.map((f) => f.calls));
    $("dashFeatures").innerHTML = feats.length ? feats.map((f) => `
      <div class="dash-feat-row">
        <span class="dash-feat-name">${esc(f.name)}</span>
        <span class="dash-feat-bar"><i style="width:${Math.round((f.calls / max) * 100)}%"></i></span>
        <span class="dash-feat-val">${f.calls} <em>${f.share}%</em></span>
      </div>`).join("") : `<div class="dash-empty">区间内还没有功能调用</div>`;
    if (ug.tts_chars) $("dashFeatures").innerHTML += `<div class="dash-feat-note">语音合成累计 ${fmtNum(ug.tts_chars)} 字</div>`;
  }

  if ($("dashHours")) {
    const hrs = d.hourly || [];
    const max = Math.max(1, ...hrs.map((h) => h.minutes));
    $("dashHours").innerHTML = `<div class="dash-hours-inner">` + hrs.map((h) => `
      <div class="dash-hour" title="${h.hour}:00 · ${h.minutes} 分钟">
        <div class="dash-hour-bar" style="height:${h.minutes > 0 ? Math.max(3, Math.round((h.minutes / max) * 100)) : 0}%"></div>
        <span>${h.hour % 3 === 0 ? h.hour : ""}</span>
      </div>`).join("") + `</div>`;
  }

  if ($("dashOps")) {
    const vers = (op.versions || []).map((v) => `${esc(v.version)} ×${v.count}`).join(" · ") || "—";
    $("dashOps").innerHTML =
      dashRow("有效授权", String(lc.valid || 0), `全部 ${lc.active || 0}`) +
      dashRow("30 天内到期", String(lc.expiring_30d || 0), "续费跟进", (lc.expiring_30d || 0) > 0) +
      dashRow("已到期授权", String(lc.expired || 0), "", (lc.expired || 0) > 0) +
      dashRow("激活绑定率", `${lc.activate_rate || 0}%`, `已绑定 ${lc.bound_licenses || 0}`) +
      dashRow("区间新增授权", String(lc.new_range || 0), "") +
      dashRow("未处理建议", String(op.feedback_new || 0), "", (op.feedback_new || 0) > 0) +
      dashRow("异常次数", String(op.errors || 0), "客户端报错", (op.errors || 0) > 0) +
      `<div class="dash-vers"><span>版本分布</span><em>${vers}</em></div>`;
  }

  if ($("dashTopBody")) {
    const rows = d.top_users || [];
    $("dashTopBody").innerHTML = rows.length ? rows.map((u) => `
      <tr>
        <td class="mono">${esc(u.machine_id)}</td>
        <td>${esc(u.version || "—")}${u.edition ? " · " + esc(({free:"免费版",pro:"进阶版",ent:"企业版",personal:"进阶版",team:"企业版"})[u.edition] || u.edition) : ""}</td>
        <td><b>${u.hours.toFixed(1)} h</b></td>
        <td>${u.mix}</td><td>${u.publish}</td><td>${u.sessions}</td>
        <td>${esc(u.last_day || "—")}</td>
      </tr>`).join("") : `<tr><td colspan="7" class="orders-empty">还没有用户上报数据</td></tr>`;
  }
}

function bindDashboard() {
  if ($("dashRange")) {
    $("dashRange").querySelectorAll("button").forEach((b) => {
      b.addEventListener("click", () => {
        S.dashDays = Number(b.dataset.days) || 30;
        dashLoad();
      });
    });
  }
  if ($("btnDashRefresh")) $("btnDashRefresh").addEventListener("click", () => dashLoad());
  if ($("dashIncludeAdmin")) $("dashIncludeAdmin").addEventListener("change", () => dashLoad());
}

init();
initUpdate();
initAsr();







