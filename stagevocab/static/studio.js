import { showClassroom } from "./classroom.js";

const byId = (id) => document.getElementById(id);
const put = (id, content) => { byId(id).textContent = content; };
const state = { current: null, exercise: null, pending: false };

async function api(path, data) {
  const options = data === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
  };
  const response = await fetch("/api" + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error);
  return result;
}

function status(message, error = false) {
  put("status", message);
  byId("status").classList.toggle("error", error);
}

async function run(action) {
  if (state.pending) return;
  state.pending = true;
  try {
    await action();
  } catch (error) {
    status(error.message, true);
  } finally {
    state.pending = false;
  }
}

function node(tag, text) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  return el;
}

function button(text, action) {
  const el = node("button", text);
  el.type = "button";
  el.addEventListener("click", action);
  return el;
}

function fill(id, values, label, value) {
  byId(id).replaceChildren(...values.map((item) => {
    const option = node("option", label(item));
    option.value = value(item);
    return option;
  }));
}

const LINKS = [
  ["left_shoulder", "right_shoulder"], ["left_shoulder", "left_elbow"],
  ["right_shoulder", "right_elbow"], ["left_elbow", "left_wrist"],
  ["right_elbow", "right_wrist"], ["left_shoulder", "hip"], ["right_shoulder", "hip"],
];
const WRIST_LABELS = { left_wrist: "左腕", right_wrist: "右腕" };
const WRIST_COLORS = { left_wrist: "#d3fff0", right_wrist: "#fbc994" };

function missingAt(frame) {
  return Object.entries(frame.joints)
    .filter(([, point]) => point === null || point === undefined)
    .map(([name]) => name);
}

function frameRanges(indexes) {
  // Turn sorted frame indexes into human-readable 1-based ranges, e.g. [6,7,8] -> "7–9".
  const ranges = [];
  for (const index of indexes) {
    const last = ranges[ranges.length - 1];
    if (last && index === last[1] + 1) last[1] = index;
    else ranges.push([index, index]);
  }
  return ranges.map(([start, stop]) => start === stop ? String(start + 1) : `${start + 1}–${stop + 1}`).join("、");
}

class Player {
  constructor(container, label) {
    this.canvas = node("canvas");
    this.canvas.width = 640;
    this.canvas.height = 360;
    this.canvas.setAttribute("aria-label", label);
    this.play = button("播放", () => this.toggle());
    this.slider = node("input");
    this.slider.type = "range";
    this.slider.min = 0;
    this.slider.setAttribute("aria-label", label + "帧");
    this.slider.addEventListener("input", () => {
      this.pause();
      this.window = [0, this.frames.length];
      this.seek(Number(this.slider.value));
    });
    this.occlusionStrip = node("div");
    this.occlusionStrip.className = "occlusion-strip";
    this.occlusionStrip.setAttribute("aria-label", label + "缺测帧");
    this.readout = node("output");
    this.controls = node("div");
    this.controls.className = "controls";
    this.controls.append(this.play, this.slider, this.readout);
    this.mount = byId(container);
    this.mount.hidden = true;
    this.mount.append(this.canvas, this.occlusionStrip, this.controls);
  }

  load(clip) {
    this.pause();
    this.frames = clip.frames;
    this.slider.max = this.frames.length - 1;
    this.window = [0, this.frames.length];
    this.missing = this.frames.map(missingAt);
    const points = this.frames.flatMap((frame) =>
      Object.values(frame.joints).filter((point) => point !== null && point !== undefined));
    const xs = points.map((p) => p[0]);
    const ys = points.map((p) => p[1]);
    const left = Math.min(...xs);
    const right = Math.max(...xs);
    const top = Math.min(...ys);
    const bottom = Math.max(...ys);
    const scale = Math.min(520 / Math.max(1, right - left), 270 / Math.max(1, bottom - top));
    this.project = ([x, y]) => [320 + (x - (left + right) / 2) * scale,
                               180 + (y - (top + bottom) / 2) * scale];
    this.renderOcclusionStrip();
    this.mount.hidden = false;
    this.seek(0);
  }

  renderOcclusionStrip() {
    const ticks = this.frames.map((frame, index) => {
      const hidden = missingAt(frame);
      const mark = node("span");
      mark.className = "occlusion-tick" + (hidden.length ? " is-missing" : "");
      mark.textContent = index + 1;
      if (hidden.length) {
        mark.classList.add(...hidden.map((name) => "missing-" + name));
        mark.title = `第 ${index + 1} 帧缺测：${hidden.map((name) => WRIST_LABELS[name]).join("、")}`;
      } else {
        mark.title = `第 ${index + 1} 帧`;
      }
      mark.addEventListener("click", () => { this.pause(); this.window = [0, this.frames.length]; this.seek(index); });
      return mark;
    });
    this.occlusionStrip.replaceChildren(...ticks);
  }

  highlightWindow(start, stop) {
    [...this.occlusionStrip.children].forEach((tick, index) => {
      tick.classList.toggle("in-window", index >= start && index < stop);
    });
  }

  segment(start, stop) {
    this.pause();
    this.window = [start, stop];
    this.highlightWindow(start, stop);
    this.seek(start);
  }

  seek(index) {
    this.index = index;
    this.slider.value = index;
    const frame = this.frames[index];
    const hidden = missingAt(frame);
    const missingText = hidden.length
      ? " · 缺测 " + hidden.map((name) => WRIST_LABELS[name]).join("、") : "";
    this.readout.textContent = (index + 1) + "/" + this.frames.length + " · " + frame.at + " ms" + missingText;
    [...this.occlusionStrip.children].forEach((tick, i) =>
      tick.classList.toggle("is-current", i === index));
    const context = this.canvas.getContext("2d");
    context.fillStyle = "#143239";
    context.fillRect(0, 0, 640, 360);
    context.lineWidth = 1;
    context.strokeStyle = "#2c4b50";
    for (let x = 40; x < 640; x += 40) {
      context.beginPath();
      context.moveTo(x, 0);
      context.lineTo(x, 360);
      context.stroke();
    }
    for (const [a, b] of LINKS) {
      if (frame.joints[a] === null || frame.joints[b] === null) continue;
      context.beginPath();
      context.moveTo(...this.project(frame.joints[a]));
      context.lineTo(...this.project(frame.joints[b]));
      context.strokeStyle = b === "right_wrist" ? "#fbc994" : "#a0ddcd";
      context.lineWidth = 7;
      context.lineCap = "round";
      context.stroke();
    }
    for (const [name, point] of Object.entries(frame.joints)) {
      if (point === null || point === undefined) {
        this.drawOccluded(name, frame);
        continue;
      }
      context.fillStyle = name === "right_wrist" ? "#fbc994" : "#d3fff0";
      context.beginPath();
      context.arc(...this.project(point), name.endsWith("wrist") ? 9 : 5, 0, Math.PI * 2);
      context.fill();
    }
    if (hidden.length) this.drawOcclusionBadge(hidden);
  }

  drawOccluded(name, frame) {
    // Anchor the "missing" marker at the elbow when the wrist reading is absent.
    const context = this.canvas.getContext("2d");
    const elbowName = name === "left_wrist" ? "left_elbow" : "right_elbow";
    const elbow = frame.joints[elbowName];
    if (!elbow) return;
    const [x, y] = this.project(elbow);
    context.save();
    context.setLineDash([5, 5]);
    context.strokeStyle = WRIST_COLORS[name] ?? "#d3fff0";
    context.lineWidth = 3;
    context.beginPath();
    context.arc(x, y, 16, 0, Math.PI * 2);
    context.stroke();
    context.restore();
    context.fillStyle = context.strokeStyle;
    context.font = "11px system-ui";
    context.fillText(WRIST_LABELS[name] + "缺测", x + 12, y - 12);
  }

  drawOcclusionBadge(hidden) {
    const context = this.canvas.getContext("2d");
    context.fillStyle = "rgba(20,50,57,.82)";
    const text = "本帧缺测：" + hidden.map((name) => WRIST_LABELS[name]).join("、");
    context.font = "13px system-ui";
    const width = context.measureText(text).width + 18;
    context.fillRect(640 - width - 10, 12, width, 26);
    context.fillStyle = "#ffd9b0";
    context.fillText(text, 640 - width - 1, 30);
  }

  pause() {
    clearTimeout(this.timer);
    this.timer = null;
    this.play.textContent = "播放";
  }

  toggle() {
    if (this.timer) return this.pause();
    if (this.index >= this.window[1] - 1) this.seek(this.window[0]);
    this.play.textContent = "暂停";
    this.tick();
  }

  tick() {
    const next = this.index + 1;
    if (next >= this.window[1]) return this.pause();
    const delay = this.frames[next].at - this.frames[this.index].at;
    this.timer = setTimeout(() => {
      this.seek(next);
      this.tick();
    }, delay);
  }
}

const source = new Player("source-player", "源片");
const reference = new Player("reference-player", "参考片");
const student = new Player("student-player", "练习片");

function sections(container, rows, player) {
  byId(container).replaceChildren(...rows.map(({ name, start, stop }) =>
    button(name + " · 帧 " + (start + 1) + "–" + stop, () => player.segment(start, stop))));
}

function renderMissingSummary(report) {
  const box = byId("missing-summary");
  if (!report || !report.total) {
    box.hidden = true;
    box.replaceChildren();
    return;
  }
  box.hidden = false;
  box.replaceChildren(
    node("h3", "腕部缺测（原片坐标保留，未插值）"),
    ...report.joints.map((row) => {
      const p = node("p", `${row.label} · 缺测 ${row.count} 帧 · 第 ${frameRanges(row.frames)} 帧`);
      p.className = "missing-line missing-joint-" + row.joint;
      return p;
    }),
  );
}

function evidenceButton(detail) {
  const visible = `可见帧 ${detail.source[0] + 1}–${detail.source[1]} / 参考 ${detail.reference[0] + 1}–${detail.reference[1]}`;
  return button(
    detail.phase + " · " + detail.label + " · 源片 " + detail.actual + " / 参考 " + detail.expected +
      " · " + visible,
    () => {
      // Jump to the longest interval where the wrists behind this metric are
      // actually visible, never to a phase span containing the occlusion.
      source.segment(...detail.source);
      reference.segment(...detail.reference);
    });
}

function unobservedNote(row) {
  const groups = new Map();
  for (const item of row.unobserved ?? []) {
    if (!groups.has(item.phase)) groups.set(item.phase, []);
    groups.get(item.phase).push(item.label);
  }
  return [...groups.entries()].map(([phase, labels]) =>
    node("p", `${phase} · ${[...new Set(labels)].join("、")}：至少一段片缺测，未纳入比较。`));
}

async function showCandidate() {
  const row = state.current.ranking.find((entry) => entry.word.id === byId("candidate").value);
  if (!row) return;
  const clip = await api("/exemplars/" + row.word.id);
  if (row.word.id !== byId("candidate").value) return showCandidate();
  reference.load(clip);
  put("meaning", row.word.label + " · " + row.word.meaning + "。" + row.word.cue);
  const evidence = row.evidence.length
    ? row.evidence.map(evidenceButton)
    : [node("p", "两段片没有共同观察到的腕部动作，无法给出可回放的差异。")];
  byId("evidence").replaceChildren(...evidence, ...unobservedNote(row));
}

async function inspect(id, title, note = "") {
  state.current = await api("/clips/" + id);
  source.load(state.current.clip);
  put("source-title", title);
  put("source-note", note);
  put("source-key", id.slice(0, 12));
  byId("source-key").title = id;
  renderMissingSummary(state.current.missing);
  sections("source-phases", state.current.phases, source);
  fill("candidate", state.current.ranking, (row) => row.word.label + " · " + row.distance,
       (row) => row.word.id);
  const verdict = byId("conclusion");
  if (state.current.conclusive) {
    verdict.hidden = true;
    verdict.replaceChildren();
    byId("candidate").value = state.current.ranking[0]?.word.id ?? "";
  } else {
    verdict.hidden = false;
    verdict.replaceChildren(node("strong", "暂不给首选"), node("p", state.current.reason));
    // No auto-selection: the teacher must compare candidates on visible evidence only.
    byId("candidate").selectedIndex = 0;
  }
  byId("rationale").value = "";
  byId("confirmed-word").value = "";
  await showCandidate();
  byId("analysis").hidden = false;
}

function view(which) {
  [source, reference, student].forEach((player) => player.pause());
  for (const name of ["teacher", "student"]) {
    byId(name).hidden = name !== which;
    byId(name + "-tab").setAttribute("aria-pressed", String(name === which));
  }
}

async function showReviews() {
  const records = await api("/reviews" + (byId("misses").checked ? "?misses=1" : ""));
  const rows = records.map((record) => {
    const box = node("article");
    box.className = "record";
    box.append(
      node("h3", "#" + record.id + " · " + record.outcome + " · " + record.word.label),
      node("p", "当时首选：" + (record.proposed?.label ?? "无") + " · " +
           record.clip_id.slice(0, 12) + (record.rationale ? " · " + record.rationale : "")),
      button("回看源片", () => run(() => inspect(record.clip_id, "确认 #" + record.id + " 的源片"))),
      button("生成并打开练习", () => run(async () => {
        const exercise = await api("/exercises", { review_id: record.id });
        await listExercises();
        await openExercise(exercise.id);
        view("student");
        status("练习已就绪");
      })),
    );
    return box;
  });
  byId("reviews").replaceChildren(...(rows.length ? rows : [node("p", "暂无记录")]));
}

async function listExercises() {
  const rows = await api("/exercises");
  fill("exercise-list", rows, (row) => "练习 #" + row.id + " · " + row.clip_id.slice(0, 8),
       (row) => row.id);
  byId("open-exercise").disabled = rows.length === 0;
}

async function openExercise(id) {
  const exercise = await api("/exercises/" + id);
  student.load(await api("/media/" + exercise.clip_id));
  state.exercise = exercise;
  byId("exercise-list").value = exercise.id;
  sections("segments", exercise.segments, student);
  byId("answers").replaceChildren(...exercise.choices.map((choice) =>
    button(choice.label, () => run(async () => {
      const result = await api("/exercises/" + state.exercise.id + "/answer", { choice: choice.id });
      const { answer, contrast } = result;
      const contrastLines = contrast.evidence.length
        ? contrast.evidence.map((item) => node("p", item.phase + " · " + item.label +
          " · " + item.actual + " / " + item.expected +
          " · 可见帧 " + (item.source[0] + 1) + "–" + item.source[1]))
        : [node("p", "两段片在关键动作上没有共同可见的腕部证据，请回看原片自行判断。")];
      const blindLines = (contrast.unobserved ?? []).map((item) => {
        const p = node("p", item.phase + " · " + item.label + "：至少一段片缺测，未参与比较。");
        p.className = "missing-line";
        return p;
      });
      byId("feedback").replaceChildren(
        node("h3", result.correct ? "答对了" : "再观察一次"),
        node("p", "确认词义：" + answer.label + "。 " + answer.meaning),
        node("p", answer.label + "：" + answer.cue),
        node("p", contrast.rival.label + "：" + contrast.rival.cue),
        ...contrastLines, ...blindLines,
      );
    }))));
  put("feedback", "");
}

byId("teacher-tab").onclick = () => view("teacher");
byId("student-tab").onclick = () => run(async () => { await listExercises(); view("student"); });
byId("open-demo").onclick = () => run(async () => {
  const demo = await api("/demos/" + byId("demos").value);
  await inspect(demo.id, demo.title, demo.note);
  status("试片已载入");
});
byId("upload").onchange = (event) => run(async () => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    if (file.size > 1_000_000) throw new Error("骨架文件超过 1 MB");
    const item = await api("/clips", JSON.parse(await file.text()));
    await inspect(item.id, file.name);
    status("骨架短片已导入");
  } finally {
    event.target.value = "";
  }
});
byId("candidate").onchange = () => run(showCandidate);
byId("review-form").onsubmit = (event) => {
  event.preventDefault();
  run(async () => {
    const record = await api("/reviews", {
      clip_id: state.current.id, word_id: byId("confirmed-word").value,
      rationale: byId("rationale").value,
    });
    await showReviews();
    status("已确认 " + record.word.label + " · " + record.outcome);
  });
};
byId("misses").onchange = () => run(showReviews);
byId("open-exercise").onclick = () => run(() => openExercise(byId("exercise-list").value));

run(async () => {
  const catalog = await api("/catalog");
  fill("demos", catalog.demos, (demo) => demo.title, (demo) => demo.id);
  fill("confirmed-word", [{ id: "", label: "选择词义" }, ...catalog.words],
       (word) => word.label, (word) => word.id);
  await showReviews();
});

byId("classroom-open").addEventListener("click", () => {
  source.pause(); reference.pause(); student.pause();
  showClassroom(byId("classroom-desk"),state.current?.id);
});
