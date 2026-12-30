(function () {
  "use strict";

  const params = new URLSearchParams(window.location.search);
  const TOKEN = params.get("token") || "";

  const I18N = {
    zh: {
      htmlLang: "zh-CN",
      missingToken: "链接缺少 ?token= 参数",
      dcIndex: "裁决结论",
      nextStep: "下一步",
      tradeoff: "权衡",
      rejectedHead: "已拦截的假引用",
      handoffTitle: "交接摘要",
      copyBrief: "复制",
      copiedBrief: "已复制",
      briefSummary: "讨论背景与附件范围",
      notesHead: "备忘（不计票）",
      roundLabel: (n) => `第 ${n} 轮`,
      roundShort: (n) => `第 ${n} 轮`,
      modeReview: "评审",
      modeVote: "投票",
      composerPlaceholder: "输入补充说明或下一轮要追问的问题...",
      addNote: "加备忘",
      startRound: (n) => `发起第 ${n} 轮`,
      running: "运行中...",
      roster: "参与席位",
      generateCard: "生成结论卡",
      strictLock: "全票锁定",
      receipt: "费用与节省",
      details: "技术明细与本机工具",
      mActual: "实际发送",
      mBaseline: "全量重发基线",
      mTok: "省下估算",
      mUsd: "API 折算",
      mCov: "用量回报",
      localClis: "本机 AI 工具",
      retry: "重试",
      liveConn: "实时同步",
      reconnecting: "重连中",
      unauthorized: "未授权",
      connErr: (s) => `错误 ${s}`,
      closedNotice: "看板已关闭，运行 way-agree reopen 可重新开启新一轮。",
      emptyRounds: "暂无评审记录，可在下方发起第一轮或运行 way-agree review。",
      runningStrip: (r, names) => `第 ${r} 轮运行中：${names}...`,
      bgError: (e) => `后台错误：${e}`,
      resumed: "复用会话",
      proofVerified: "已核实",
      proofRelocated: (from, to) => `行号纠偏 ${from}→${to}`,
      proofKilled: "假引用已作废",
      sumVerified: (n) => `${n} 项已核实`,
      sumKilled: (n) => `${n} 条假引用拦截`,
      sumApproved: (n) => `${n} 席通过`,
      receiptZero: "额外花费 $0 · 复用已有订阅",
      receiptSaved: (tok, usd) => `额外花费 $0 · 少发约 ${tok} tokens（折合 ${usd}）`,
      receiptExtra: (tok, usd) => `额外花费 $0 · 补发约 ${tok} tokens（折合 ${usd}）`,
      receiptTag: (r, t) => ` · ${r}/${t} 复用会话`,
      lockOk: (n) => `全部 ${n} 席一致通过，无已核实问题。`,
      lockReadOnly: "只读视图",
      lockClosed: (st) => `当前状态：${st}`,
      fbNeedNote: "请先输入内容。",
      fbNoteAdded: "已添加备忘（不计票）。",
      fbStarted: (m) => `已发起${m === "vote" ? "投票" : "评审"}轮...`,
      fbLocked: "已全票锁定。",
      fbFinalized: "已生成结论卡。",
      fbRetry: (name) => `正在重试 ${name}...`,
      missingCli: "未安装",
      boardStatus: {
        OPEN: { label: "评审中", dot: "dot-blue", cls: "chip" },
        FINALIZED: { label: "已出结论", dot: "dot-muted", cls: "chip" },
        LOCKED: { label: "已锁定", dot: "dot-blue", cls: "chip chip-primary" },
      },
      verdictStatus: {
        PASS: { label: "可以推进", dot: "dot-green", cls: "chip" },
        DO_NOT_SHIP: { label: "先别推进", dot: "dot-red", cls: "chip" },
        NEEDS_DECISION: { label: "需你拍板", dot: "dot-amber", cls: "chip" },
        INCOMPLETE: { label: "信息不全", dot: "dot-red", cls: "chip" },
      },
      seatStatus: {
        THINKING: { label: "思考中", dot: "dot-green" },
        SIGN_OFF: { label: "通过", dot: "dot-green" },
        VETO: { label: "反对", dot: "dot-red" },
        ERROR: { label: "失败", dot: "dot-red" },
        INVALID_REF: { label: "引用作废", dot: "dot-amber" },
        OPEN: { label: "待定", dot: "dot-muted" },
        PENDING: { label: "等待中", dot: "dot-muted" },
      },
      modeName: {
        review: "评审",
        vote: "投票",
        manual: "手动",
      },
      translateReason(raw) {
        const s = String(raw || "");
        let m;
        if ((m = s.match(/^([^:]+):\s*line\s+(\d+)\s+out of range\s*\(file has\s+(\d+)\s+lines\)\.?$/i))) {
          return `${m[1]} 第 ${m[2]} 行超出范围（文件共 ${m[3]} 行）`;
        }
        if ((m = s.match(/^([^:]+):\s*range\s+(\d+-\d+)\s+out of range\s*\(file has\s+(\d+)\s+lines\)\.?$/i))) {
          return `${m[1]} 第 ${m[2]} 行超出范围（文件共 ${m[3]} 行）`;
        }
        if ((m = s.match(/^File '([^']+)' not found in reviewed snapshot\.?$/i))) {
          return `本次评审代码中不存在文件 ${m[1]}`;
        }
        if ((m = s.match(/^Quoted snippet `[^`]*` not found near cited line\(s\)\.?$/i))) {
          return "引用片段与该行源码不匹配";
        }
        if ((m = s.match(/^Quoted snippet `[^`]*` not found in ([^\s]+)\s*\(may be a suggested fix/i))) {
          return `代码片段未在 ${m[1]} 中出现（可能是建议写法）`;
        }
        if (/beyond captured snapshot window/i.test(s)) {
          return "超出前 2000 行快照范围，未核实";
        }
        return s;
      },
      blockReason(raw) {
        if (!raw) return "等待席位完成...";
        let m;
        if ((m = raw.match(/(\d+)\s+verified objection\(s\) pending \((.+)\)/))) {
          return `${m[1]} 条已核实反对意见待处理：${m[2]}`;
        }
        if ((m = raw.match(/(\d+)\s+seat\(s\) failed \((.+)\)/))) {
          return `${m[1]} 席运行失败：${m[2]}`;
        }
        if ((m = raw.match(/(\d+)\s+seat\(s\) pending \((.+)\)/))) {
          return `${m[1]} 席等待中：${m[2]}`;
        }
        if ((m = raw.match(/(\d+)\s+seat\(s\) still OPEN \((.+)\)/))) {
          return `${m[1]} 席尚未表态：${m[2]}`;
        }
        if ((m = raw.match(/Incomplete coverage \((\d+) gap\(s\)\): (.+)/))) {
          return `代码未完整覆盖（${m[1]} 处）：${m[2]}`;
        }
        return raw;
      },
      headline(verdict, raw, dc, codeAccess) {
        const s = String(raw || "");
        if (dc && dc.synthesized_by) return s;
        const issues = (dc.verified_issues || []).length;
        const killed = (dc.rejected_citations || []).length;
        if (verdict === "DO_NOT_SHIP" && s.startsWith("Do not ship yet")) {
          const head = codeAccess ? "先修再发" : "先别推进";
          const unit = codeAccess ? `项问题已核实` : `条反对意见待确认`;
          return killed ? `${head}：${issues} ${unit}，${killed} 条假引用已拦截` : `${head}：${issues} ${unit}`;
        }
        if (verdict === "PASS" && s.startsWith("Safe to proceed")) {
          return killed ? `可以推进：全员一致通过（已拦截 ${killed} 条假引用）` : "可以推进：全员一致通过，无已核实问题";
        }
        if (verdict === "INCOMPLETE" && s.startsWith("Cannot decide yet")) {
          return "信息不全：有席位失败或超时，请先重试";
        }
        if (verdict === "NEEDS_DECISION" && s.startsWith("Partial coverage")) {
          return "覆盖不全：部分代码或提示词被截断，需人工复核";
        }
        if (verdict === "NEEDS_DECISION" && s.startsWith("Needs your call")) {
          return "需你拍板：无硬性阻断，请复核待定意见";
        }
        return s;
      },
      nextStepText(verdict, raw, dc, codeAccess) {
        const s = String(raw || "");
        if (dc && dc.synthesized_by) return s;
        if (s.startsWith("Fix before merging: ")) {
          const body = s.slice("Fix before merging: ".length);
          return `${codeAccess ? "先处理：" : "重点确认："}${body}`;
        }
        if (s === "Proceed with merge or implementation.") {
          return codeAccess ? "可以合入或继续实施。" : "可以按结论推进。";
        }
        if (s === "Proceed with the reviewed proposal/patch.") {
          return codeAccess ? "可以按评审结果合入或实施。" : "可以按讨论结论推进。";
        }
        if (s.startsWith("Retry failed seat(s)")) {
          return "点失败席位旁的「重试」，完成后重新生成结论卡。";
        }
        if (s.startsWith("Review omitted/truncated items manually: ")) {
          return `请人工补看被截断/跳过的内容：${s.slice("Review omitted/truncated items manually: ".length)}`;
        }
        if (s === "Skim the open remarks below and confirm whether to proceed.") {
          return "浏览下方待定意见，确认无风险即可继续。";
        }
        return s;
      },
    },
    en: {
      htmlLang: "en",
      missingToken: "Missing ?token= in URL",
      dcIndex: "Verdict",
      nextStep: "Next",
      tradeoff: "Trade-off",
      rejectedHead: "Fake citations killed",
      handoffTitle: "Handoff brief",
      copyBrief: "Copy",
      copiedBrief: "Copied",
      briefSummary: "Brief & scope",
      notesHead: "Notes (non-voting)",
      roundLabel: (n) => `Round ${n}`,
      roundShort: (n) => `Round ${n}`,
      modeReview: "review",
      modeVote: "vote",
      composerPlaceholder: "Add context or a follow-up question for the next round...",
      addNote: "Add note",
      startRound: (n) => `Start round ${n}`,
      running: "Running...",
      roster: "Seats",
      generateCard: "Update verdict",
      strictLock: "Strict lock",
      receipt: "Cost & savings",
      details: "Details & local CLIs",
      mActual: "Actual sent",
      mBaseline: "Full resend baseline",
      mTok: "Est. avoided",
      mUsd: "Ref. API equiv.",
      mCov: "Usage reported",
      localClis: "Local AI CLIs",
      retry: "Retry",
      liveConn: "live",
      reconnecting: "reconnecting",
      unauthorized: "unauthorized",
      connErr: (s) => `err ${s}`,
      closedNotice: "Board is closed. Run way-agree reopen to start a new version.",
      emptyRounds: "No rounds yet. Start a round below or run way-agree review.",
      runningStrip: (r, names) => `Round ${r} running: ${names}...`,
      bgError: (e) => `Background error: ${e}`,
      resumed: "resumed",
      proofVerified: "Verified",
      proofRelocated: (from, to) => `Relocated ${from}→${to}`,
      proofKilled: "Killed",
      sumVerified: (n) => `${n} verified`,
      sumKilled: (n) => `${n} fake killed`,
      sumApproved: (n) => `${n} approved`,
      receiptZero: "Extra spend $0 · existing subscriptions",
      receiptSaved: (tok, usd) => `Extra spend $0 · avoided ~${tok} tokens (${usd} ref)`,
      receiptExtra: (tok, usd) => `Extra spend $0 · resent ~${tok} extra tokens (${usd} ref)`,
      receiptTag: (r, t) => ` · ${r}/${t} resumed`,
      lockOk: (n) => `All ${n} seats agreed with 0 verified issues.`,
      lockReadOnly: "Read-only viewer.",
      lockClosed: (st) => `Status: ${st}`,
      fbNeedNote: "Enter a note first.",
      fbNoteAdded: "Added non-voting note.",
      fbStarted: (m) => `Started ${m} round...`,
      fbLocked: "Locked unanimously.",
      fbFinalized: "Updated verdict card.",
      fbRetry: (name) => `Retrying ${name}...`,
      missingCli: "missing",
      boardStatus: {
        OPEN: { label: "OPEN", dot: "dot-blue", cls: "chip" },
        FINALIZED: { label: "FINALIZED", dot: "dot-muted", cls: "chip" },
        LOCKED: { label: "LOCKED", dot: "dot-blue", cls: "chip chip-primary" },
      },
      verdictStatus: {
        PASS: { label: "Ready", dot: "dot-green", cls: "chip" },
        DO_NOT_SHIP: { label: "Hold", dot: "dot-red", cls: "chip" },
        NEEDS_DECISION: { label: "Your call", dot: "dot-amber", cls: "chip" },
        INCOMPLETE: { label: "Incomplete", dot: "dot-red", cls: "chip" },
      },
      seatStatus: {
        THINKING: { label: "Running", dot: "dot-green" },
        SIGN_OFF: { label: "Approved", dot: "dot-green" },
        VETO: { label: "Blocked", dot: "dot-red" },
        ERROR: { label: "Error", dot: "dot-red" },
        INVALID_REF: { label: "Invalid ref", dot: "dot-amber" },
        OPEN: { label: "Open", dot: "dot-muted" },
        PENDING: { label: "Pending", dot: "dot-muted" },
      },
      modeName: {
        review: "REVIEW",
        vote: "VOTE",
        manual: "MANUAL",
      },
      translateReason(raw) {
        return String(raw || "");
      },
      blockReason(raw) {
        return raw || "Waiting for seats...";
      },
      headline(_verdict, raw) {
        return raw || "";
      },
      nextStepText(_verdict, raw) {
        return raw || "";
      },
    },
  };

  function resolveInitialLang() {
    const q = (params.get("lang") || "").toLowerCase();
    if (q === "zh" || q === "en") return q;
    try {
      const saved = localStorage.getItem("wayagree_lang");
      if (saved === "zh" || saved === "en") return saved;
    } catch (_e) {
      // ignore
    }
    return (navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en";
  }

  let LANG = resolveInitialLang();
  let lastSnap = null;
  let connStateKey = "reconnecting";

  function t() {
    return I18N[LANG] || I18N.zh;
  }

  function authUrl(path) {
    if (!TOKEN) return path;
    const sep = path.includes("?") ? "&" : "?";
    return `${path}${sep}token=${encodeURIComponent(TOKEN)}`;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function makeChip(label, dotCls, extraCls) {
    const chip = el("span", extraCls || "chip");
    chip.appendChild(el("i", `dot ${dotCls || "dot-muted"}`));
    chip.appendChild(el("span", "", label));
    return chip;
  }

  function setChip(node, label, dotCls, cls) {
    node.className = cls || "chip";
    node.innerHTML = "";
    node.appendChild(el("i", `dot ${dotCls || "dot-muted"}`));
    node.appendChild(el("span", "", label));
  }

  function seatStatusMeta(entry, liveItem, _roundNum, curVersion) {
    const d = t();
    if (liveItem && liveItem.status === "THINKING") {
      return { key: "THINKING", ...d.seatStatus.THINKING };
    }
    if (!entry) return { key: "PENDING", ...d.seatStatus.PENDING };
    if (curVersion && entry.resolution_version && Number(entry.resolution_version) !== Number(curVersion)) {
      return { key: "PENDING", ...d.seatStatus.PENDING };
    }
    const vote = entry.vote || "OPEN";
    if (vote === "OPEN" && entry.rejected_citations && entry.rejected_citations.length > 0) {
      return { key: "INVALID_REF", ...d.seatStatus.INVALID_REF };
    }
    const meta = d.seatStatus[vote] || d.seatStatus.OPEN;
    return { key: vote, ...meta };
  }

  function cleanDisplayBody(raw) {
    const lines = String(raw || "").replace(/\r\n/g, "\n").split("\n");
    const out = [];
    for (const line of lines) {
      const tr = line.trim();
      if (/^`?(?:\*\*)?(FINAL_UNANIMOUS_SIGN_OFF|UNANIMOUS_SIGN_OFF)(?:\*\*)?`?$/.test(tr)) {
        continue;
      }
      out.push(line.replace(/^(\s*(?:[-*]\s+)?)(?:\*\*)?VETO[A-Z0-9_.\-]*(?:\*\*)?\s*[:：]\s*(?:\*\*)?\s*/, "$1"));
    }
    return out.join("\n").trim();
  }

  function appendInline(parent, text) {
    const pattern = /(`[^`]+`|\*\*[^*]+\*\*)/g;
    let lastIndex = 0;
    let match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > lastIndex) {
        parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      const token = match[0];
      if (token.startsWith("`")) {
        parent.appendChild(el("code", "", token.slice(1, -1)));
      } else {
        parent.appendChild(el("strong", "", token.slice(2, -2)));
      }
      lastIndex = pattern.lastIndex;
    }
    if (lastIndex < text.length) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
  }

  function renderMarkdown(container, raw) {
    container.innerHTML = "";
    const text = String(raw || "");
    if (!text.trim()) return;
    const lines = text.replace(/\r\n/g, "\n").split("\n");
    let inFence = false;
    let fenceBuf = [];
    let listEl = null;

    function flushList() {
      if (listEl) {
        container.appendChild(listEl);
        listEl = null;
      }
    }

    for (const line of lines) {
      if (line.trim().startsWith("```")) {
        flushList();
        if (inFence) {
          const pre = document.createElement("pre");
          pre.appendChild(el("code", "", fenceBuf.join("\n")));
          container.appendChild(pre);
          fenceBuf = [];
          inFence = false;
        } else {
          inFence = true;
        }
        continue;
      }
      if (inFence) {
        fenceBuf.push(line);
        continue;
      }
      const trimmed = line.trim();
      if (!trimmed) {
        flushList();
        continue;
      }
      const listMatch = trimmed.match(/^[-*]\s+(.*)$/);
      if (listMatch) {
        if (!listEl) listEl = document.createElement("ul");
        const li = document.createElement("li");
        appendInline(li, listMatch[1]);
        listEl.appendChild(li);
        continue;
      }
      flushList();
      if (/^#{1,3}\s+/.test(trimmed)) {
        const p = document.createElement("p");
        const h = el("strong", "");
        appendInline(h, trimmed.replace(/^#+\s+/, ""));
        p.appendChild(h);
        container.appendChild(p);
      } else {
        const p = document.createElement("p");
        appendInline(p, trimmed);
        container.appendChild(p);
      }
    }
    flushList();
    if (inFence && fenceBuf.length) {
      const pre = document.createElement("pre");
      pre.appendChild(el("code", "", fenceBuf.join("\n")));
      container.appendChild(pre);
    }
  }

  function fmtInt(n) {
    return Number(n || 0).toLocaleString();
  }

  function setFeedback(msg) {
    document.getElementById("composer-feedback").textContent = msg || "";
  }

  function updateConnIndicator(stateKey, textOverride) {
    connStateKey = stateKey;
    const dot = document.getElementById("conn-dot");
    const txt = document.getElementById("conn-text");
    if (!dot || !txt) return;
    if (stateKey === "live") {
      dot.className = "dot dot-sm dot-green";
      txt.textContent = textOverride || t().liveConn;
    } else if (stateKey === "reconnecting") {
      dot.className = "dot dot-sm dot-amber";
      txt.textContent = textOverride || t().reconnecting;
    } else {
      dot.className = "dot dot-sm dot-red";
      txt.textContent = textOverride || stateKey;
    }
  }

  const MODEL_MARKS = {
    claude: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2.15" stroke-linecap="round" aria-hidden="true"><path d="M12 2.6v18.8M2.6 12h18.8M5.35 5.35l13.3 13.3M18.65 5.35l-13.3 13.3"/></svg>',
    codex: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.2l7.6 4.4v8.8L12 20.8l-7.6-4.4V7.6L12 3.2z"/><path d="M12 8.2l3.3 1.9v3.8L12 15.8l-3.3-1.9v-3.8L12 8.2z"/><path d="M12 3.2v5M19.6 7.6l-4.3 2.5M19.6 16.4l-4.3-2.5M12 20.8v-5M4.4 16.4l4.3-2.5M4.4 7.6l4.3 2.5"/></svg>',
    grok: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="7.4"/><path d="M6.2 17.8L17.8 6.2"/></svg>',
    antigravity: '<svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M12 3.2C9.5 3.2 8.2 7.2 6.8 11.4C5.6 15 4.4 17.6 3.1 18.8C2.4 19.5 2.7 20.6 3.7 20.7C5.3 20.9 6.9 19.4 8.2 17.4C9.5 15.3 10.6 13.7 12 13.7C13.4 13.7 14.5 15.3 15.8 17.4C17.1 19.4 18.7 20.9 20.3 20.7C21.3 20.6 21.6 19.5 20.9 18.8C19.6 17.6 18.4 15 17.2 11.4C15.8 7.2 14.5 3.2 12 3.2Z"/></svg>',
    gemini: '<svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M12 2.2Q12 12 21.8 12Q12 12 12 21.8Q12 12 2.2 12Q12 12 12 2.2Z"/></svg>',
    deepseek: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 14.2c2.8-5.2 6.8-7.4 11.4-6.4 2.4.5 4.2 2 5.6 4.1-2.5-.5-4.3.2-5.6 1.7-2.6 3-6.7 3.8-11.4.6z"/></svg>',
    kimi: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15.8 14.8a6.8 6.8 0 01-7.4-9.8A7.8 7.8 0 1019 15.6a6.7 6.7 0 01-3.2-.8z"/></svg>',
    cursor: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" aria-hidden="true"><path d="M12 2.8l8 4.6v9.2L12 21.2l-8-4.6V7.4L12 2.8z"/><path d="M12 12l8-4.6M12 12v9.2M12 12L4 7.4"/></svg>',
    node: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.65" aria-hidden="true"><circle cx="12" cy="12" r="5.5"/><circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none"/></svg>',
  };

  function makeModelMark(name, seatKey) {
    const key = `${name || ""} ${seatKey || ""}`.toLowerCase();
    let svg = MODEL_MARKS.node;
    if (key.includes("claude")) svg = MODEL_MARKS.claude;
    else if (key.includes("codex") || key.includes("gpt") || key.includes("openai")) svg = MODEL_MARKS.codex;
    else if (key.includes("grok") || key.includes("xai")) svg = MODEL_MARKS.grok;
    else if (key.includes("antigravity") || /\bagy\b/.test(key)) svg = MODEL_MARKS.antigravity;
    else if (key.includes("gemini")) svg = MODEL_MARKS.gemini;
    else if (key.includes("deepseek")) svg = MODEL_MARKS.deepseek;
    else if (key.includes("kimi")) svg = MODEL_MARKS.kimi;
    else if (key.includes("cursor")) svg = MODEL_MARKS.cursor;
    const span = el("span", "model-mark");
    span.setAttribute("aria-hidden", "true");
    span.innerHTML = svg;
    return span;
  }

  function attachGlide(container, selector, activeClass, thumbClass, isRail) {
    if (!container) return null;
    const thumb = document.createElement("span");
    thumb.className = thumbClass;
    thumb.setAttribute("aria-hidden", "true");
    container.classList.add("has-glide");
    container.insertBefore(thumb, container.firstChild);
    let ready = false;
    function update(instant) {
      const active = container.querySelector(`${selector}.${activeClass}`);
      if (!active || !active.offsetWidth) {
        thumb.style.opacity = "0";
        return;
      }
      const snap = instant || !ready;
      if (snap) thumb.classList.add("is-instant");
      thumb.style.width = `${active.offsetWidth}px`;
      if (isRail) {
        thumb.style.transform = `translate3d(${active.offsetLeft}px, 0, 0)`;
      } else {
        thumb.style.height = `${active.offsetHeight}px`;
        thumb.style.transform = `translate3d(${active.offsetLeft}px, ${active.offsetTop}px, 0)`;
      }
      thumb.style.opacity = "1";
      if (snap) {
        void thumb.offsetWidth;
        thumb.classList.remove("is-instant");
        ready = true;
      }
    }
    window.requestAnimationFrame(() => update(true));
    return { update };
  }

  let langGlide = null;
  let modeGlide = null;

  function applyStaticChrome() {
    const d = t();
    document.documentElement.lang = d.htmlLang;
    document.querySelectorAll(".lang-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-lang") === LANG);
    });
    if (langGlide) langGlide.update(false);
    if (modeGlide) modeGlide.update(true);
    document.getElementById("dc-index").textContent = d.dcIndex;
    document.getElementById("lbl-next-step").textContent = d.nextStep;
    document.getElementById("lbl-tradeoff").textContent = d.tradeoff;
    document.getElementById("lbl-rejected-head").textContent = d.rejectedHead;
    document.getElementById("lbl-handoff-title").textContent = d.handoffTitle;
    document.getElementById("btn-copy-brief").textContent = d.copyBrief;
    document.getElementById("lbl-brief-summary").textContent = d.briefSummary;
    document.getElementById("lbl-notes-head").textContent = d.notesHead;
    document.getElementById("btn-mode-review").textContent = d.modeReview;
    document.getElementById("btn-mode-vote").textContent = d.modeVote;
    document.getElementById("round-delta").placeholder = d.composerPlaceholder;
    document.getElementById("btn-note").textContent = d.addNote;
    document.getElementById("lbl-roster").textContent = d.roster;
    document.getElementById("btn-finalize").textContent = d.generateCard;
    document.getElementById("btn-lock").textContent = d.strictLock;
    document.getElementById("lbl-receipt").textContent = d.receipt;
    document.getElementById("lbl-details").textContent = d.details;
    document.getElementById("lbl-m-actual").textContent = d.mActual;
    document.getElementById("lbl-m-baseline").textContent = d.mBaseline;
    document.getElementById("lbl-m-tok").textContent = d.mTok;
    document.getElementById("lbl-m-usd").textContent = d.mUsd;
    document.getElementById("lbl-m-cov").textContent = d.mCov;
    document.getElementById("lbl-local-clis").textContent = d.localClis;
    document.getElementById("closed-notice").textContent = d.closedNotice;
    if (connStateKey === "live" || connStateKey === "reconnecting") {
      updateConnIndicator(connStateKey);
    }
  }

  async function postJson(url, payload) {
    const resp = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-WayAgree-Token": TOKEN,
      },
      body: JSON.stringify(payload),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    return data;
  }

  function render(snap) {
    lastSnap = snap;
    const d = t();
    applyStaticChrome();

    document.title = `WayAgree — ${snap.title || "Review"}`;
    document.getElementById("board-title").textContent = snap.title || "Untitled";

    const stMeta = d.boardStatus[snap.status || "OPEN"] || d.boardStatus.OPEN;
    setChip(document.getElementById("status-chip"), stMeta.label, stMeta.dot, stMeta.cls);

    const errBanner = document.getElementById("error-banner");
    if (snap.last_error) {
      errBanner.textContent = d.bgError(snap.last_error);
      errBanner.classList.remove("hidden");
    } else {
      errBanner.classList.add("hidden");
    }

    document.getElementById("link-board").href = authUrl("/api/board.md");
    const linkRes = document.getElementById("link-res");
    if (snap.resolution_available) {
      linkRes.href = authUrl("/api/resolution.md");
      linkRes.classList.remove("hidden");
    } else {
      linkRes.classList.add("hidden");
    }

    // Hero Decision Card
    const dcPanel = document.getElementById("decision-panel");
    const dc = snap.decision_card;
    if (dc && dc.headline) {
      dcPanel.classList.remove("hidden");
      const codeAccess = Boolean(snap.code_access);
      const baseMeta = d.verdictStatus[dc.verdict] || { label: dc.verdict || "—", dot: "dot-muted", cls: "chip" };
      const vMeta =
        dc.verdict === "DO_NOT_SHIP" && codeAccess
          ? { ...baseMeta, label: LANG === "zh" ? "先修再发" : "Fix first" }
          : baseMeta;
      setChip(document.getElementById("dc-verdict"), vMeta.label, vMeta.dot, vMeta.cls);
      document.getElementById("dc-headline").textContent = d.headline(dc.verdict, dc.headline, dc, codeAccess);

      // Summary dots strip (VI 3.0 7px dots)
      const dotsWrap = document.getElementById("dc-summary-dots");
      dotsWrap.innerHTML = "";
      const vCnt = (dc.verified_issues || []).length;
      const kCnt = (dc.rejected_citations || []).length;
      const aCnt = (dc.agreed || []).length;
      if (vCnt || kCnt || aCnt) {
        dotsWrap.classList.remove("hidden");
        if (vCnt) {
          const item = el("span", "summary-dot-item");
          item.appendChild(el("i", "dot dot-red"));
          item.appendChild(el("span", "", d.sumVerified(vCnt)));
          dotsWrap.appendChild(item);
        }
        if (kCnt) {
          const item = el("span", "summary-dot-item");
          item.appendChild(el("i", "dot dot-amber"));
          item.appendChild(el("span", "", d.sumKilled(kCnt)));
          dotsWrap.appendChild(item);
        }
        if (aCnt) {
          const item = el("span", "summary-dot-item");
          item.appendChild(el("i", "dot dot-green"));
          item.appendChild(el("span", "", d.sumApproved(aCnt)));
          dotsWrap.appendChild(item);
        }
      } else {
        dotsWrap.classList.add("hidden");
      }

      const nextTxt = d.nextStepText(dc.verdict, dc.next_step, dc, Boolean(snap.code_access));
      const nextRow = document.getElementById("dc-next-row");
      if (nextTxt) {
        document.getElementById("dc-next").textContent = nextTxt;
        nextRow.classList.remove("hidden");
      } else {
        nextRow.classList.add("hidden");
      }

      const tradeoffRow = document.getElementById("dc-tradeoff-row");
      const tradeoffTxt = String(dc.tradeoff || "").trim();
      if (tradeoffTxt) {
        document.getElementById("dc-tradeoff").textContent = tradeoffTxt;
        tradeoffRow.classList.remove("hidden");
      } else {
        tradeoffRow.classList.add("hidden");
      }

      const rejPanel = document.getElementById("rejected-panel");
      const rejList = document.getElementById("rejected-list");
      rejList.innerHTML = "";
      const rejected = dc.rejected_citations || [];
      if (rejected.length) {
        rejPanel.classList.remove("hidden");
        for (const r of rejected) {
          const li = document.createElement("li");
          const ref = r.file_refs && r.file_refs.length ? ` ${r.file_refs.join(", ")}` : "";
          li.appendChild(el("span", "ref-bad", `${r.author}${ref}`));
          li.appendChild(document.createTextNode(` · ${d.translateReason(r.reason)}`));
          rejList.appendChild(li);
        }
      } else {
        rejPanel.classList.add("hidden");
      }

      const handoffBox = document.getElementById("handoff-details");
      const handoffPre = document.getElementById("agent-brief-text");
      if (dc.agent_brief) {
        handoffPre.textContent = dc.agent_brief;
        handoffBox.classList.remove("hidden");
      } else {
        handoffPre.textContent = "";
        handoffBox.classList.add("hidden");
      }
    } else {
      dcPanel.classList.add("hidden");
    }

    // Collapsed Brief
    renderMarkdown(document.getElementById("brief-body"), snap.brief || "");
    const ctxTags = document.getElementById("context-tags");
    ctxTags.innerHTML = "";
    for (const c of snap.context_blocks || []) {
      const label = `${c.label || c.kind}${c.truncated ? " · truncated" : ""}`;
      ctxTags.appendChild(el("span", "chip chip-quiet", label));
    }

    const notesPanel = document.getElementById("notes-panel");
    const notesList = document.getElementById("notes-list");
    notesList.innerHTML = "";
    const notes = snap.notes || [];
    if (notes.length) {
      notesPanel.classList.remove("hidden");
      for (const n of notes) {
        notesList.appendChild(el("li", "", `[${n.author}] ${n.text}`));
      }
    } else {
      notesPanel.classList.add("hidden");
    }

    const liveStrip = document.getElementById("live-strip");
    const thinking = Object.values(snap.live || {}).filter((x) => x && x.status === "THINKING");
    if (thinking.length > 0) {
      liveStrip.textContent = d.runningStrip(thinking[0].round, thinking.map((x) => x.author).join(", "));
      liveStrip.classList.remove("hidden");
    } else {
      liveStrip.classList.add("hidden");
    }

    // Rounds timeline
    const roundsWrap = document.getElementById("rounds-container");
    roundsWrap.innerHTML = "";
    const rounds = snap.rounds || [];
    if (!rounds.length) {
      roundsWrap.appendChild(el("div", "empty-state", d.emptyRounds));
    }
    for (const r of rounds) {
      const grp = el("section", "round-group");
      const head = el("div", "round-heading");
      head.appendChild(el("h2", "", d.roundLabel(r.round)));
      const modeLbl = (d.modeName && d.modeName[r.mode]) || r.mode || "REVIEW";
      head.appendChild(el("span", "mono quiet-meta", modeLbl));
      grp.appendChild(head);
      if (r.delta) grp.appendChild(el("div", "round-delta", r.delta));

      const entries = (r.entries || []).slice().sort((a, b) => {
        const rank = (item) => {
          if (item.vote === "VETO") return 0;
          if (item.rejected_citations && item.rejected_citations.length) return 1;
          if (item.vote === "ERROR") return 2;
          return 3;
        };
        return rank(a) - rank(b);
      });
      for (const item of entries) {
        const card = el("article", "entry");
        const eHead = el("div", "entry-head");
        const authorWrap = el("span", "entry-author-wrap");
        authorWrap.appendChild(makeModelMark(item.author, item.seat_key));
        authorWrap.appendChild(el("span", "entry-author", item.author));
        eHead.appendChild(authorWrap);
        const meta = el("div", "entry-meta");
        if (item.resumed) meta.appendChild(el("span", "", d.resumed));
        if (item.elapsed_s !== null && item.elapsed_s !== undefined) {
          meta.appendChild(el("span", "", `${Number(item.elapsed_s).toFixed(1)}s`));
        }
        const sm = seatStatusMeta(item, null, r.round, null);
        meta.appendChild(makeChip(sm.label, sm.dot));
        eHead.appendChild(meta);
        card.appendChild(eHead);

        const cleaned = cleanDisplayBody(item.text || "");
        if (cleaned) {
          const body = el("div", "md-body");
          renderMarkdown(body, cleaned);
          card.appendChild(body);
        }

        for (const v of item.verified_vetoes || []) {
          const refStr = v.file_refs && v.file_refs.length ? v.file_refs.join(", ") : "";
          const row = el("div", "proof-row");
          if (v.status === "RELOCATED") {
            row.appendChild(el("i", "dot dot-sm dot-amber"));
            row.appendChild(el("span", "proof-label", d.proofRelocated(v.relocated_from, v.relocated_to)));
            if (refStr) row.appendChild(el("span", "", refStr));
          } else {
            row.appendChild(el("i", "dot dot-sm dot-green"));
            row.appendChild(el("span", "proof-label", d.proofVerified));
            if (refStr) row.appendChild(el("span", "", refStr));
          }
          card.appendChild(row);
        }
        for (const rej of item.rejected_citations || []) {
          const row = el("div", "proof-row");
          row.appendChild(el("i", "dot dot-sm dot-red"));
          row.appendChild(el("span", "proof-label", d.proofKilled));
          const refStr = rej.file_refs && rej.file_refs.length ? rej.file_refs.join(", ") : rej.key;
          row.appendChild(el("span", "claimed", refStr));
          row.appendChild(el("span", "", `· ${d.translateReason(rej.reason)}`));
          card.appendChild(row);
        }
        grp.appendChild(card);
      }
      roundsWrap.appendChild(grp);
    }

    // Unified right sidebar
    const c = snap.consensus || {};
    document.getElementById("consensus-round").textContent = c.round ? d.roundShort(c.round) : "—";
    const roster = document.getElementById("roster");
    roster.innerHTML = "";
    const latestRound = rounds.length ? rounds[rounds.length - 1] : null;
    const byKey = {};
    if (latestRound) {
      for (const e of latestRound.entries || []) byKey[e.seat_key || e.author] = e;
    }
    const keys = (c.expected && c.expected.length) ? c.expected : Object.keys(byKey);
    const liveMap = snap.live || {};
    const closed = snap.status === "LOCKED" || snap.status === "FINALIZED";

    for (const k of keys) {
      const entry = byKey[k];
      const liveItem = liveMap[k];
      const row = el("div", "roster-row");
      const label = (entry && entry.author) || (liveItem && liveItem.author) || k;
      const seatWrap = el("span", "seat-label");
      seatWrap.appendChild(makeModelMark(label, k));
      seatWrap.appendChild(el("span", "", label));
      row.appendChild(seatWrap);
      const right = el("div", "roster-right");
      const sm = seatStatusMeta(entry, liveItem, latestRound ? latestRound.round : 0, snap.resolution_version);
      right.appendChild(makeChip(sm.label, sm.dot));
      if (sm.key === "ERROR" && !snap.read_only_server && !closed && !k.startsWith("voter:")) {
        const retryBtn = el("button", "btn btn-secondary btn-xs", d.retry);
        retryBtn.type = "button";
        retryBtn.addEventListener("click", async () => {
          try {
            await postJson("/api/retry", { seat: k, round: latestRound ? latestRound.round : null });
            setFeedback(d.fbRetry(label));
          } catch (err) {
            setFeedback(err.message);
          }
        });
        right.appendChild(retryBtn);
      }
      row.appendChild(right);
      roster.appendChild(row);
    }

    const lockBtn = document.getElementById("btn-lock");
    const finBtn = document.getElementById("btn-finalize");
    const reason = document.getElementById("lock-reason");
    if (closed || snap.read_only_server) {
      lockBtn.disabled = true;
      finBtn.disabled = true;
      const closedLbl = (d.boardStatus[snap.status] || { label: snap.status }).label;
      reason.textContent = snap.read_only_server ? d.lockReadOnly : d.lockClosed(closedLbl);
    } else {
      lockBtn.disabled = !c.can_lock;
      finBtn.disabled = !rounds.length || Boolean(snap.round_running);
      reason.textContent = c.can_lock ? d.lockOk(c.total) : d.blockReason(c.block_reason);
    }

    const m = snap.metrics || {};
    const pct = Number(m.saved_pct || 0);
    const savedTok = Number(m.saved_tokens_est || 0);
    const pctEl = document.getElementById("saved-pct");
    pctEl.textContent = `${pct > 0 ? "+" : ""}${pct.toFixed(1)}%`;
    pctEl.className = pct < 0 ? "mono saved-pct saved-neg" : "mono saved-pct";

    if (m.attempted_calls && savedTok !== 0) {
      let sub = savedTok > 0
        ? d.receiptSaved(fmtInt(savedTok), m.headline_usd || "$0.00")
        : d.receiptExtra(fmtInt(Math.abs(savedTok)), m.headline_usd || "$0.00");
      const resumed = Number(m.resumed_calls || 0);
      const r2 = Number(m.resumable_round2_calls || 0);
      if (r2 > 0) sub += d.receiptTag(resumed, r2);
      document.getElementById("receipt-sub").textContent = sub;
    } else {
      document.getElementById("receipt-sub").textContent = d.receiptZero;
    }

    document.getElementById("meter-fill").style.width = `${Math.max(0, Math.min(100, pct))}%`;
    document.getElementById("m-actual").textContent = `${fmtInt(m.actual_chars)} chars`;
    document.getElementById("m-baseline").textContent = `${fmtInt(m.baseline_chars)} chars`;
    document.getElementById("m-tok-est").textContent = `${fmtInt(savedTok)} tokens`;
    const usdNum = Number(m.api_cost_saved_usd || 0);
    document.getElementById("m-usd").textContent = usdNum < 0 ? `-$${Math.abs(usdNum).toFixed(4)}` : `$${usdNum.toFixed(4)}`;
    document.getElementById("m-cov").textContent = `${m.usage_reported_calls || 0}/${m.total_calls || 0}`;
    document.getElementById("m-formula").textContent = m.formula_note || "";

    const alist = document.getElementById("adapters-list");
    alist.innerHTML = "";
    for (const a of snap.detected_adapters || []) {
      const row = el("div", "adapter-row");
      const aWrap = el("span", "adapter-label");
      aWrap.appendChild(makeModelMark(a.display_name, a.id || a.name));
      aWrap.appendChild(el("span", a.installed ? "" : "muted", a.display_name));
      row.appendChild(aWrap);
      const tag = a.installed
        ? `${a.supports_resume ? "resume" : "stateless"} · ${a.read_only_level}`
        : d.missingCli;
      row.appendChild(el("span", a.installed ? "mono" : "mono muted", tag));
      alist.appendChild(row);
    }

    const comp = document.getElementById("composer-panel");
    const closedNotice = document.getElementById("closed-notice");
    if (snap.read_only_server || closed) {
      comp.classList.add("hidden");
      closedNotice.classList.toggle("hidden", !closed);
    } else {
      comp.classList.remove("hidden");
      closedNotice.classList.add("hidden");
      const nextRn = rounds.length ? rounds[rounds.length - 1].round + 1 : 1;
      document.getElementById("composer-title").textContent = d.roundShort(nextRn);
      const runBtn = document.getElementById("btn-run-round");
      runBtn.disabled = Boolean(snap.round_running);
      runBtn.textContent = snap.round_running ? d.running : d.startRound(nextRn);
    }
  }

  document.querySelectorAll(".lang-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.getAttribute("data-lang");
      if (next !== "zh" && next !== "en") return;
      LANG = next;
      try {
        localStorage.setItem("wayagree_lang", next);
      } catch (_e) {
        // ignore
      }
      if (lastSnap) render(lastSnap);
      else applyStaticChrome();
    });
  });

  const modeSeg = document.getElementById("round-mode-seg");
  if (modeSeg) {
    modeSeg.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.getAttribute("data-mode") || "vote";
        document.getElementById("round-mode").value = mode;
        modeSeg.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        if (modeGlide) modeGlide.update(false);
      });
    });
  }

  langGlide = attachGlide(document.getElementById("lang-toggle"), ".lang-btn", "active", "lang-thumb", true);
  modeGlide = attachGlide(modeSeg, ".seg-btn", "active", "seg-thumb", false);
  window.addEventListener("resize", () => {
    if (langGlide) langGlide.update(true);
    if (modeGlide) modeGlide.update(true);
  });

  if (!window.matchMedia || !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    document.querySelectorAll(".card-aura, .side-card, .composer").forEach((card) => {
      let cx = 24, cy = 14, cop = 0.42;
      let tx = 24, ty = 14, top = 0.42;
      let raf = 0, last = 0;
      const step = (now) => {
        const dt = Math.min(0.05, Math.max(0.001, (now - last) / 1000));
        last = now;
        const k = 1 - Math.exp(-dt * 7.2);
        cx += (tx - cx) * k;
        cy += (ty - cy) * k;
        cop += (top - cop) * k;
        card.style.setProperty("--gx", `${cx.toFixed(2)}%`);
        card.style.setProperty("--gy", `${cy.toFixed(2)}%`);
        card.style.setProperty("--sheen-op", cop.toFixed(3));
        if (Math.abs(tx - cx) < 0.08 && Math.abs(ty - cy) < 0.08 && Math.abs(top - cop) < 0.005) {
          cx = tx; cy = ty; cop = top;
          card.style.setProperty("--gx", `${cx.toFixed(2)}%`);
          card.style.setProperty("--gy", `${cy.toFixed(2)}%`);
          card.style.setProperty("--sheen-op", cop.toFixed(3));
          raf = 0;
          return;
        }
        raf = window.requestAnimationFrame(step);
      };
      const kick = () => {
        if (!raf) {
          last = performance.now();
          raf = window.requestAnimationFrame(step);
        }
      };
      card.addEventListener("pointermove", (ev) => {
        const r = card.getBoundingClientRect();
        if (!r.width || !r.height) return;
        tx = ((ev.clientX - r.left) / r.width) * 100;
        ty = ((ev.clientY - r.top) / r.height) * 100;
        top = 1;
        kick();
      });
      card.addEventListener("pointerleave", () => {
        tx = 24; ty = 14; top = 0.42;
        kick();
      });
    });
  }

  const copyBriefBtn = document.getElementById("btn-copy-brief");
  if (copyBriefBtn) {
    copyBriefBtn.addEventListener("click", async (evt) => {
      evt.preventDefault();
      evt.stopPropagation();
      const txt = (lastSnap && lastSnap.decision_card && lastSnap.decision_card.agent_brief) || "";
      if (!txt) return;
      let copied = false;
      try {
        await navigator.clipboard.writeText(txt);
        copied = true;
      } catch (_err) {
        try {
          const ta = document.createElement("textarea");
          ta.value = txt;
          document.body.appendChild(ta);
          ta.select();
          copied = Boolean(document.execCommand("copy"));
          document.body.removeChild(ta);
        } catch (_e2) {
          copied = false;
        }
      }
      if (copied) {
        copyBriefBtn.textContent = t().copiedBrief;
        setTimeout(() => { copyBriefBtn.textContent = t().copyBrief; }, 1600);
      } else {
        setFeedback(LANG === "zh" ? "复制失败，请展开手动复制。" : "Copy failed — expand and copy manually.");
      }
    });
  }

  document.getElementById("btn-note").addEventListener("click", async () => {
    const text = document.getElementById("round-delta").value.trim();
    if (!text) return setFeedback(t().fbNeedNote);
    try {
      await postJson("/api/note", { author: "Moderator", text, voter: false });
      document.getElementById("round-delta").value = "";
      setFeedback(t().fbNoteAdded);
    } catch (err) {
      setFeedback(err.message);
    }
  });

  document.getElementById("btn-run-round").addEventListener("click", async () => {
    const mode = document.getElementById("round-mode").value;
    const models = document.getElementById("round-models").value.trim() || "auto";
    const delta = document.getElementById("round-delta").value.trim();
    try {
      await postJson("/api/round", { mode, models, delta });
      document.getElementById("round-delta").value = "";
      setFeedback(t().fbStarted(mode));
    } catch (err) {
      setFeedback(err.message);
    }
  });

  document.getElementById("btn-lock").addEventListener("click", async () => {
    try {
      await postJson("/api/lock", {});
      setFeedback(t().fbLocked);
    } catch (err) {
      setFeedback(err.message);
    }
  });

  document.getElementById("btn-finalize").addEventListener("click", async () => {
    try {
      await postJson("/api/finalize", {});
      setFeedback(t().fbFinalized);
    } catch (err) {
      setFeedback(err.message);
    }
  });

  async function bootstrap() {
    applyStaticChrome();
    if (!TOKEN) {
      document.getElementById("board-title").textContent = t().missingToken;
      updateConnIndicator("unauthorized", t().unauthorized);
      return;
    }
    try {
      const resp = await fetch(authUrl("/api/state"), { cache: "no-store" });
      if (resp.ok) render(await resp.json());
      else updateConnIndicator("err", t().connErr(resp.status));
    } catch (_err) {
      // SSE retries
    }

    const es = new EventSource(authUrl("/api/events"));
    es.onopen = () => updateConnIndicator("live");
    es.addEventListener("state", (evt) => {
      try {
        render(JSON.parse(evt.data));
      } catch (_err) {
        // ignore
      }
    });
    es.onerror = () => updateConnIndicator("reconnecting");
  }

  bootstrap();
})();
