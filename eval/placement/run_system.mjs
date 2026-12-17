// The whole system, as the web page runs it: the message goes through lib/dialog.ts, to /chat when the
// rules aren't sure, and to /placements for a spot. node run_system.mjs <runs>
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { categoryName, CLAIMS, decide, fromReading, targetNames } from "../../web-ui/src/lib/dialog.ts";

const API = process.env.API ?? "http://127.0.0.1:8110";
const EXAM = process.env.EXAM ?? "instructions";
const OUT = process.env.OUT ?? (EXAM === "instructions" ? "results/system.json" : "results2/system.json");
const here = new URL(".", import.meta.url).pathname;
const exam = JSON.parse(execFileSync("python3", ["-c", `import json;from ${EXAM} import EXAM;print(json.dumps(EXAM))`], { cwd: here }));
const got = await (await fetch(`${API}/rooms/room_filled`)).json();
const room = got.room ?? got;
const size = Object.fromEntries((await (await fetch(`${API}/assets`)).json()).map((a) => [a.name, a.size.map((v) => Math.round(v * 100))]));
const ITEMS = [["02", "table_set", "一桌四椅"], ["06", "white_bed", "白色床"], ["07", "white_wardrobe", "白色衣櫃"], ["01", "single_chair", "單椅"],
  ["03", "dog", "狗"], ["04", "shark", "鯊魚"], ["09", "office_chair", "辦公椅"], ["05", "wood_bed", "木床"], ["08", "wood_wardrobe", "木衣櫃"]]
  .map(([id, asset, name]) => ({ id, asset, name, size: size[asset].join(" × "), small: Math.max(...size[asset]) <= 80 }));
const ctx = { items: ITEMS, placed: [], current: null, room };
const count = {};
for (const o of room.objects) count[categoryName(o.category)] = (count[categoryName(o.category)] ?? 0) + 1;

async function read(text) {
  const res = await fetch(`${API}/chat`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({
    messages: [{ role: "user", text }], items: ITEMS.map((i) => `${i.name} ${i.size.replaceAll(" ", "")}`),
    room: Object.entries(count).map(([n, k]) => (k > 1 ? `${n} ${k} 個` : n)), placed: [], names: ITEMS.map((i) => i.name), targets: targetNames(ctx) }) });
  const r = await res.json();
  return (r.action === "chat" ? null : fromReading(r, ctx, text)) ?? { type: "say", text: CLAIMS.test(r.reply) ? "?" : r.reply };
}

async function place(text) {
  const t0 = performance.now();
  let out = decide(text, null, ctx), model = false;
  if (out.type === "chat") { model = true; out = await read(text); }
  const done = (o) => ({ text, model, seconds: (performance.now() - t0) / 1000, ...o });
  if (out.type !== "run") return done({ answer: null, why: out.text ?? out.type });
  const item = ITEMS.find((i) => i.id === out.task.itemIds[0]);
  const { targets, relation } = out.task.place;
  const action = { asset: item.asset, relation, targets };
  let job = await (await fetch(`${API}/rooms/room_filled/placements`, { method: "POST", headers: { "content-type": "application/json" },
    body: JSON.stringify({ instruction: `把${item.name}放到${out.task.place.text}`, existing: [], assets: [], action, suggest: false }) })).json();
  while (["queued", "running"].includes(job.status)) {
    await new Promise((r) => setTimeout(r, 50));
    job = await (await fetch(`${API}/placements/${job.id}`)).json();
  }
  fetch(`${API}/placements/${job.id}`, { method: "DELETE" });
  const a = job.result?.accepted?.[0];
  if (!a) return done({ action, answer: null, why: job.result?.status ?? job.error });
  return done({ action, target: a.target_id, answer: { asset: a.asset, pose: [a.pose.center[0], a.pose.center[1], a.base_center[2], a.pose.rotation[2]] } });
}

const runs = [];
for (let i = 0; i < Number(process.argv[2] ?? 3); i++) {
  const run = [];
  for (const [text] of exam) run.push(await place(text));
  runs.push(run);
  console.log("run", i + 1, "placed", run.filter((r) => r.answer).length, "of", run.length);
}
writeFileSync(`${here}${OUT}`, JSON.stringify(runs, null, 1));
for (const r of runs[0]) console.log(r.answer ? "放" : "—", r.text, r.model ? "(model)" : "", r.seconds.toFixed(1), r.answer ? `${r.action.relation} ${r.target}` : r.why);
