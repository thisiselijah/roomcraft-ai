// node --test: the chat's dialog, without the page or the services.
import assert from "node:assert/strict";
import test from "node:test";
import { advance, checkedPlace, CLAIMS, decide, fromReading, offers, targetNames, voice } from "./dialog.ts";

voice.random = () => 0;

const ITEMS = [
  ["02", "table_set", "一桌四椅"], ["06", "white_bed", "白色床"], ["07", "white_wardrobe", "白色衣櫃"],
  ["01", "single_chair", "單椅"], ["03", "dog", "狗"], ["04", "shark", "鯊魚"], ["09", "office_chair", "辦公椅"],
  ["05", "wood_bed", "木床"], ["08", "wood_wardrobe", "木衣櫃"],
].map(([id, asset, name]) => ({ id, asset, name, small: ["dog", "shark"].includes(asset), size: "1 × 2 × 3" }));
const OWN = { id: "g1", asset: null, name: "小矮櫃", small: true };

/** The default bedroom. */
const ROOM = {
  objects: [
    [0, "nightstand", -1.2, -0.16], [1, "painting", 0.35, 0.16], [2, "bed", -2.3, 0.79], [3, "carpet", -0.77, 1.76],
    [4, "chair", -1.2, 3.01], [5, "desk", 0.05, 2.54], [6, "bookcase", -2.65, 3.39], [7, "carpet", -1.9, 3.84],
    [8, "curtain", -1.62, 4.69],
  ].map(([id, category, x, y]) => ({ id, category, center: [x, y, 0.5] })),
  openings: { windows: [[-1.6, 4.76]], doors: [[-0.17, -0.41], [-0.47, 3.89]] },
  walls: 6,
};
const DOG = { objectId: "obj-1", itemId: "03", name: "狗", where: "床旁邊" };
const WARDROBE = { objectId: "obj-2", itemId: "07", name: "白色衣櫃", where: "書桌旁邊" };
const context = (over = {}) => ({ items: ITEMS, placed: [], current: null, room: ROOM, ...over });

/** Sends messages one after another; returns the last outcome. */
function talk(messages, ctx = context()) {
  let pending = null;
  let out;
  for (const m of messages) {
    out = decide(m, pending, ctx);
    if (out.type === "say") {
      if (out.pending !== undefined) pending = out.pending;
    } else pending = out.type === "chat" ? out.pending : null;
  }
  return out;
}
const runs = (messages, expected, ctx) => {
  const out = talk(messages, ctx);
  assert.equal(out.type, "run", `${messages.join(" / ")} -> ${JSON.stringify(out)}`);
  const { task } = out;
  const t = task.place.targets;
  assert.deepEqual(
    { what: task.itemIds[0] ?? task.objectIds[0], relation: task.place.relation, at: t.length === 1 ? `${t[0].kind}:${t[0].id}` : t.length },
    { relation: "next_to", ...expected }, messages.join(" / "),
  );
  return out;
};
const says = (messages, pattern, ctx) => {
  const out = talk(messages, ctx);
  assert.equal(out.type, "say", `${messages.join(" / ")} -> ${JSON.stringify(out)}`);
  assert.match(out.text, pattern, messages.join(" / "));
  return out;
};
const labels = (out) => out.choices.map((c) => c.label);

test("the promised conversation", () => {
  const first = says(["我能放衣櫃進去嗎"], /^可以！有白色衣櫃和木衣櫃，要放哪一個？$/);
  assert.deepEqual(labels(first), ["白色衣櫃", "木衣櫃"]);
  says(["我能放衣櫃進去嗎", "白色的"], /^白色衣櫃要放在哪裡？例如床旁邊/);
  runs(["我能放衣櫃進去嗎", "白色的", "床旁邊"], { what: "07", at: "object:2" });
});

test("complete requests", () => {
  const bed = "object:2";
  const desk = "object:5";
  runs(["把鯊魚擺到床上"], { what: "04", relation: "on", at: bed });
  runs(["把狗放到床旁邊"], { what: "03", at: bed });
  runs(["把狗放到書桌底下"], { what: "03", relation: "under", at: desk });
  runs(["把白色衣櫃放到床旁邊"], { what: "07", at: bed });
  runs(["白色的衣櫃放在床邊"], { what: "07", at: bed });
  runs(["請幫我在書桌旁邊放一張辦公椅"], { what: "09", at: desk });
  runs(["床旁邊放一隻狗"], { what: "03", at: bed });
  runs(["桌子上面放鯊魚"], { what: "04", relation: "on", at: desk });
  runs(["把木頭衣櫃放到牆邊"], { what: "08", at: 6 });
  runs(["辦公椅靠窗放"], { what: "09", at: "window:0" });
  runs(["辦公椅隨便放"], { what: "09", at: 9 });
  runs(["把单椅放到书桌旁边"], { what: "01", at: desk });
  runs(["把單椅放到椅子旁邊"], { what: "01", at: "object:4" });
  runs(["我想要一隻狗,放在床頭櫃旁邊"], { what: "03", at: "object:0" });
  runs(["可以把白色衣櫃放在書櫃旁邊嗎？"], { what: "07", at: "object:6" });
  runs(["狗放在靠窗的地毯上"], { what: "03", relation: "on", at: "object:7" });
  runs(["狗放在書桌旁邊的地毯上"], { what: "03", relation: "on", at: "object:3" });
  runs(["把狗放到 #3 的地毯上"], { what: "03", relation: "on", at: "object:3" });
  runs(["把狗放到ID 7 的地毯上"], { what: "03", relation: "on", at: "object:7" });
  assert.match(runs(["狗放在床的左邊"], { what: "03", at: bed }).task.note, /不能指定前後左右/);
  assert.match(runs(["把狗放在床跟書桌中間"], { what: "03", at: desk }).task.note, /中間/);
});

test("asks for what is missing", () => {
  says(["放一張椅子"], /有單椅和辦公椅，要放哪一個/);
  says(["我想放一張床"], /有白色床和木床/);
  runs(["放一張椅子在床旁邊", "第二個"], { what: "09", at: "object:2" });
  runs(["放一張椅子", "辦公椅，放在書桌旁邊"], { what: "09", at: "object:5" });
  runs(["放一張椅子", "都可以", "你決定"], { what: "01", at: 9 });
  runs(["放狗", "書桌", "上面"], { what: "03", relation: "on", at: "object:5" });
  runs(["放狗", "放書桌", "底下"], { what: "03", relation: "under", at: "object:5" });
  runs(["放白色衣櫃", "床"], { what: "07", at: "object:2" });
  const carpets = says(["把狗放到地毯上"], /這裡有 2 個地毯，要放在哪一個的上面/);
  assert.equal(new Set(labels(carpets)).size, 3);
  runs(["把狗放到地毯上", "第一個"], { what: "03", relation: "on", at: "object:3" });
  runs(["把狗放到地毯上", "都可以"], { what: "03", relation: "on", at: 2 });
  says(["放一個黑色的衣櫃"], /^沒有黑色的。有白色衣櫃和木衣櫃/);
  says(["放衣櫃", "紅色的"], /^沒有紅色的。/);
  says(["放衣櫃", "木頭的", "算了"], /先不放/);
  says(["放衣櫃", "白色的", "不要放在床旁邊"], /不放那裡.*要放在哪裡/);
  runs(["放衣櫃", "白色的", "那改放到書桌旁邊"], { what: "07", at: "object:5" });
  // A new request instead of an answer.
  runs(["放衣櫃", "把狗放到床旁邊"], { what: "03", at: "object:2" });
  runs(["放衣櫃", "白色的", "改放狗好了", "床上"], { what: "03", relation: "on", at: "object:2" });
});

test("explains what it can't do", () => {
  says(["把狗放到沙發旁邊"], /沒有沙發/);
  says(["把狗放到書櫃裡面"], /看不到書櫃裡面/);
  says(["把狗放到門口"], /擋住門/);
  says(["把狗放到 #9 的地毯上"], /沒有編號 9 的地毯，有的是 #3、#7/);
  says(["放一台電視"], /目前沒有電視可以放/);
  says(["放一隻貓"], /目前沒有貓可以放/);
  says(["把狗轉90度"], /還沒有放狗/);
  says(["把狗放到白色衣櫃上面"], /只能放在它旁邊/, context({ placed: [WARDROBE] }));
});

test("questions", () => {
  for (const q of ["有哪些家具", "有哪些家具？", "可以放什麼", "能放什麼東西", "房間裡可以放什麼"]) says([q], /可以放.*一桌四椅/);
  for (const q of ["房間裡有什麼", "現在房間有哪些家具", "這裡有什麼東西？"]) says([q], /掃描到的有.*地毯（2 個）/);
  says(["房間裡有什麼"], /你放進來的有床旁邊的狗。/, context({ placed: [DOG] }));
  const beside = says(["床旁邊可以放什麼"], /想在床旁邊放什麼/);
  const out = decide(beside.choices[4].fill, beside.pending, context());
  assert.equal(out.type, "run");
  says(["你好"], /嗨/);
  says(["謝謝"], /不客氣/);
});

test("removes", () => {
  const both = context({ placed: [DOG, WARDROBE], current: "obj-2" });
  const removes = (m, ids, ctx = both) => assert.deepEqual(talk(m, ctx), { type: "remove", objectIds: ids }, m.join(" / "));
  removes(["把衣櫃刪掉"], ["obj-2"]);
  removes(["刪掉狗"], ["obj-1"]);
  removes(["把床旁邊的狗刪掉"], ["obj-1"]);
  removes(["把它刪掉"], ["obj-2"]);
  removes(["移除狗"], ["obj-1"]);
  removes(["狗不要了"], ["obj-1"]);
  removes(["全部刪掉"], ["obj-1", "obj-2"]);
  removes(["把狗和衣櫃刪掉"], ["obj-1", "obj-2"]);
  const two = context({ placed: [DOG, { ...DOG, objectId: "obj-3", where: "書桌旁邊" }] });
  assert.deepEqual(labels(says(["把狗刪掉"], /哪一個/, two)), ["床旁邊的狗", "書桌旁邊的狗", "全部刪掉"]);
  removes(["把狗刪掉", "第二個"], ["obj-3"], two);
  removes(["把所有的狗刪掉"], ["obj-1", "obj-3"], two);
  says(["把床刪掉"], /原本就有的，不能刪除/, both);
  says(["把鯊魚刪掉"], /還沒有放鯊魚/, both);
  says(["刪掉"], /還沒有放進任何家具/);
  assert.equal(talk(["復原"], both).type, "undo");
});

test("moves", () => {
  const both = context({ placed: [DOG, WARDROBE], current: "obj-2" });
  runs(["把狗移到書桌旁邊"], { what: "obj-1", at: "object:5" }, both);
  runs(["把床旁邊的狗移到書桌上"], { what: "obj-1", relation: "on", at: "object:5" }, both);
  runs(["把狗從床旁邊移到書桌旁邊"], { what: "obj-1", at: "object:5" }, both);
  runs(["把它搬到床旁邊"], { what: "obj-2", at: "object:2" }, both);
  runs(["把狗移到衣櫃旁邊"], { what: "obj-1", at: "placed:obj-2" }, both);
  runs(["把狗換個位置", "窗戶旁邊"], { what: "obj-1", at: "window:0" }, both);
  runs(["把狗改放到書桌旁邊"], { what: "obj-1", at: "object:5" }, both);
  runs(["改到床旁邊"], { what: "obj-2", at: "object:2" }, both);
  runs(["把它放到床旁邊"], { what: "obj-2", at: "object:2" }, both);
  says(["把床移到窗邊"], /不能移動/, both);
  says(["把鯊魚移到床上"], /還沒有鯊魚/, both);
  runs(["把鯊魚移到床上", "好"], { what: "04", relation: "on", at: "object:2" }, both);
});

test("adjusts a placed object where it is", () => {
  const both = context({ placed: [DOG, WARDROBE], current: "obj-2" });
  const adjusts = (m, id, adjust) => assert.deepEqual(talk([m], both), { type: "adjust", objectIds: [id], adjust }, m);
  adjusts("把狗轉90度", "obj-1", { turn: 90 });
  adjusts("把狗右轉45度", "obj-1", { turn: -45 });
  adjusts("把狗往左轉四十五度", "obj-1", { turn: 45 });
  adjusts("衣櫃轉一百八十度", "obj-2", { turn: 180 });
  adjusts("轉個方向", "obj-2", { turn: 90 });
  adjusts("把它轉過來", "obj-2", { turn: 180 });
  adjusts("轉半圈", "obj-2", { turn: 180 });
  adjusts("把狗往上移20公分", "obj-1", { shift: "up", by: 0.2 });
  adjusts("把狗往上移 1 公尺", "obj-1", { shift: "up", by: 1 });
  adjusts("高一點", "obj-2", { shift: "up", by: 0.1 });
  adjusts("把狗降低三十公分", "obj-1", { shift: "down", by: 0.3 });
  adjusts("把狗左移", "obj-1", { shift: "left", by: 0.2 });
  adjusts("衣櫃往右邊一點", "obj-2", { shift: "right", by: 0.1 });
  adjusts("往前推50cm", "obj-2", { shift: "forward", by: 0.5 });
  adjusts("把狗放到地上", "obj-1", { shift: "floor", by: 0.2 });
  says(["把狗轉向窗戶"], /轉幾度/, both);
  says(["把狗放到地上"], /狗要放在哪裡/);
  // These are places, not adjustments.
  runs(["把狗往左移到書桌旁邊"], { what: "obj-1", at: "object:5" }, both);
  runs(["把狗放到書桌上面"], { what: "obj-1", relation: "on", at: "object:5" }, both);
  runs(["把旋轉椅放到床旁邊"], { what: "09", at: "object:2" }, both);
});

test("turns what is in the way when told to", () => {
  const out = decide("牠太擋路了，轉個方向", null, context({ placed: [DOG], current: DOG.objectId }));
  assert.deepEqual([out.type, out.objectIds, out.adjust], ["adjust", [DOG.objectId], { turn: 90 }]);
});

test("follows up on what was done", () => {
  const spot = { targets: [{ kind: "object", id: 5 }], relation: "next_to", text: "書桌旁邊" };
  const ctx = context({ placed: [DOG, { ...WARDROBE, place: spot }], current: "obj-2" });
  // The dog that is there, or another one.
  runs(["把狗放到床上"], { what: "obj-1", relation: "on", at: "object:2" }, ctx);
  runs(["狗狗坐床上"], { what: "obj-1", relation: "on", at: "object:2" }, ctx);
  runs(["放一隻狗在床上"], { what: "03", relation: "on", at: "object:2" }, ctx);
  runs(["再放一隻狗到床上"], { what: "03", relation: "on", at: "object:2" }, ctx);
  runs(["把狗放到床上"], { what: "03", relation: "on", at: "object:2" });
  // Something else in its place.
  for (const m of ["換成木頭的", "把白色衣櫃換成木衣櫃", "換成木衣櫃"]) {
    assert.equal(runs([m], { what: "08", at: "object:5" }, ctx).task.replace, "obj-2", m);
  }
  runs(["把狗換成鯊魚", "床上"], { what: "04", relation: "on", at: "object:2" }, ctx);
  runs(["把它換到床旁邊"], { what: "obj-2", at: "object:2" }, ctx);
  runs(["不對，是床旁邊"], { what: "obj-2", at: "object:2" }, ctx);
  runs(["不對，我是說床"], { what: "obj-2", at: "object:2" }, ctx);
  for (const m of ["我後悔了", "不對", "放錯了"]) assert.equal(talk([m], ctx).type, "undo", m);
  assert.deepEqual(talk(["全部重來"], ctx).objectIds, ["obj-1", "obj-2"]);
  says(["再來一個"], /白色衣櫃要放在哪裡/, ctx);
  says(["狗擋到路了"], /狗要移到哪裡/, ctx);
  assert.deepEqual(talk(["狗離床遠一點"], ctx).adjust, { away: [-2.3, 0.79], from: "床", by: 0.3 });
  assert.deepEqual(talk(["狗太靠近衣櫃了"], ctx).adjust, { away: "obj-2", from: "衣櫃", by: 0.3 });
  says(["狗在哪裡"], /你放進來的有床旁邊的狗/, ctx);
  says(["我剛剛放了什麼"], /床旁邊的狗/, ctx);
  says(["衣櫃面向床"], /轉幾度/, ctx);
});

test("understands what something is for, sizes and fits", () => {
  says(["我要坐的"], /單椅和辦公椅/);
  says(["有沒有可以睡覺的"], /有白色床和木床/);
  says(["幫我放可愛的東西"], /有狗和鯊魚/);
  assert.equal(talk(["我工作好累"]).type, "chat");
  says(["衣櫃多大"], /白色衣櫃是 1 × 2 × 3 公分，木衣櫃是/);
  const both = talk(["放衣櫃", "兩個都要"]);
  assert.deepEqual([both.type, both.pending.tasks.length], ["say", 2]);
  assert.equal(runs(["放得下木床嗎"], { what: "05", at: 9 }).task.check, true);
  assert.equal(runs(["書桌旁邊放得下木衣櫃嗎"], { what: "08", at: "object:5" }).task.check, true);
  assert.ok(!runs(["可以把木衣櫃放在書桌旁邊嗎"], { what: "08", at: "object:5" }).task.check);
});

test("leaves what it only half understands to the model", () => {
  const ctx = context({ placed: [DOG, WARDROBE], current: "obj-2" });
  for (const m of ["那隻狗看了好煩", "衣櫃還是用木頭的好了", "狗跟床擠在一起了", "狗狗好像很孤單，給牠找個伴", "衣櫃拿掉，太醜了"]) {
    assert.equal(talk([m], ctx).type, "chat", m);
  }
  runs(["床那邊再多一張可以坐的", "單椅"], { what: "01", at: "object:2" }, ctx);
  runs(["麻煩在書桌旁邊放一張辦公椅"], { what: "09", at: "object:5" }, ctx);

  const read = (r) => fromReading({ item: "", new_item: "", target: "", relation: "", reply: "", ...r }, ctx, r.said ?? `${r.item}`);
  const does = (r, what, at, relation = "next_to") => {
    const { task } = read(r);
    assert.deepEqual([task.itemIds[0] ?? task.objectIds[0], task.place.relation, task.place.targets[0].id], [what, relation, at], JSON.stringify(r));
  };
  // Every piece of furniture in every place it may name.
  for (const it of ITEMS) {
    for (const target of targetNames(ctx)) {
      const out = read({ action: "place", item: it.name, target, relation: "旁邊" });
      assert.ok(out.type === "run" ? out.task.itemIds[0] === it.id : out.pending?.tasks[0].itemIds[0] === it.id, `${it.name} ${target} ${JSON.stringify(out)}`);
    }
  }
  does({ action: "place", item: "鯊魚", target: "床", relation: "上面" }, "04", 2, "on");
  does({ action: "move", item: "狗", target: "窗戶", relation: "旁邊" }, "obj-1", 0);
  does({ action: "move", item: "狗", target: "白色衣櫃", relation: "旁邊" }, "obj-1", "obj-2");
  does({ action: "move", item: "", target: "你決定" }, "obj-2", 0);
  assert.match(read({ action: "move", item: "狗" }).text, /狗要移到哪裡/);
  assert.equal(read({ action: "swap", item: "白色衣櫃", new_item: "木衣櫃" }).pending.tasks[0].replace, "obj-2");
  assert.deepEqual(read({ action: "turn", item: "狗" }).adjust, { turn: 90 });
  assert.equal(read({ action: "up", item: "狗" }).adjust.shift, "up");
  assert.equal(read({ action: "down", item: "狗" }).adjust.shift, "down");
  // Removing is asked first.
  const remove = read({ action: "remove", item: "狗" });
  assert.match(remove.text, /要把狗拿掉嗎/);
  assert.deepEqual(decide("好", remove.pending, ctx), { type: "remove", objectIds: ["obj-1"] });
  assert.deepEqual(decide("好", read({ action: "clear" }).pending, ctx).objectIds, ["obj-1", "obj-2"]);
  // What isn't there can't be changed.
  does({ action: "move", item: "鯊魚", target: "床", relation: "上面" }, "04", 2, "on");
  for (const action of ["swap", "turn", "up", "remove"]) assert.match(read({ action, item: "鯊魚" }).text, /還沒有放鯊魚進來/, action);
  assert.match(read({ action: "swap", item: "鯊魚", new_item: "單椅" }).text, /單椅要放在哪裡/);
  // So is furniture the user didn't name.
  const idea = read({ action: "place", item: "單椅", target: "書桌", relation: "旁邊", said: "我想要讀書的角落" });
  assert.match(idea.text, /可以在書桌旁邊放單椅，要試試看嗎/);
  assert.equal(decide("好", idea.pending, ctx).task.place.text, "書桌旁邊");
  assert.match("沒問題，白色衣櫃換成木衣櫃囉！", CLAIMS);
  assert.equal(read({ action: "chat", reply: "嗨" }), null);
});

test("several at once", () => {
  const next = (m) => {
    const out = talk(m);
    assert.equal(out.type, "run", JSON.stringify(out));
    return [out, advance(out.rest, context())];
  };
  let [a, b] = next(["把狗放到床旁邊，鯊魚放到書桌上"]);
  assert.deepEqual([a.task.itemIds, b.task.itemIds, b.task.place.text], [["03"], ["04"], "書桌上面"]);
  [a, b] = next(["把狗和鯊魚放到床旁邊"]);
  assert.deepEqual([a.task.place.text, b.task.place.text], ["床旁邊", "床旁邊"]);
  [a, b] = next(["狗、鯊魚放到床旁邊"]);
  assert.deepEqual([a.task.place.text, b.task.itemIds], ["床旁邊", ["04"]]);
  [a, b] = next(["在書桌旁邊放兩張辦公椅"]);
  assert.deepEqual([a.rest.length, b.task.itemIds], [1, ["09"]]);
});

test("the user's own furniture", () => {
  const ctx = context({ items: [...ITEMS, OWN] });
  runs(["把小矮櫃放到床旁邊"], { what: "g1", at: "object:2" }, ctx);
  says(["放一個櫃子"], /白色衣櫃、木衣櫃和小矮櫃/, ctx);
  runs(["放一個my desk在床旁邊"], { what: "g2", at: "object:2" }, context({ items: [{ ...OWN, id: "g2", name: "My Desk" }] }));
  // The newest of one name.
  runs(["把小矮櫃放到床旁邊"], { what: "g1", at: "object:2" }, context({ items: [OWN, { ...OWN, id: "old" }] }));
});

test("leaves other words for a place to the model", () => {
  const out = talk(["把狗放到可以睡覺的地方旁邊"]);
  assert.deepEqual([out.type, out.instruction], ["model", "把狗放到可以睡覺的地方旁邊"]);
  assert.equal(talk(["放狗", "睡覺的地方旁邊"]).type, "model");
  assert.equal(talk(["Put the dog next to the bed"], context()).type, "model");
});

test("talks when there is nothing to do", () => {
  for (const m of ["今天天氣如何", "這個房間好醜", "幫我想想怎麼佈置比較溫馨", "哈哈", "狗太大了", "哪個衣櫃比較大", "你覺得狗放哪裡好"]) {
    assert.equal(talk([m]).type, "chat", m);
  }
  assert.deepEqual(labels(talk(["哪個衣櫃比較大"])), ["放白色衣櫃", "放木衣櫃"]);
  // The open question stays open.
  const aside = talk(["放衣櫃", "哪個比較大"]);
  assert.deepEqual([aside.type, aside.pending.ask, labels(aside)], ["chat", "item", ["白色衣櫃", "木衣櫃"]]);
  runs(["放衣櫃", "哪個衣櫃比較大", "木的", "你覺得呢", "床旁邊"], { what: "08", at: "object:2" });
  runs(["放衣櫃", "我比較喜歡白色的", "書桌旁邊比較好"], { what: "07", at: "object:5" });
  assert.deepEqual(labels({ choices: offers("放狗或鯊魚都很可愛", context()) }), ["放狗", "放鯊魚"]);
  assert.match("我已經把狗放到床旁邊了", CLAIMS);
  assert.doesNotMatch("狗放在床旁邊很可愛", CLAIMS);
});

test("only needs the room to place something", () => {
  const none = context({ room: null });
  says(["有哪些家具"], /可以放/, none);
  says(["我想放衣櫃"], /哪一個/, none);
  assert.equal(talk(["把狗放到床上"], none).type, "need-room");
  assert.equal(talk(["房間裡有什麼"], none).type, "need-room");
});

test("offers places the service checked", () => {
  assert.equal(checkedPlace({ id: "wall:1", category: "wall", relation: "next_to" }).label, "牆邊");
  assert.deepEqual(checkedPlace({ id: 5, category: "desk", relation: "next_to" }).fill.place.targets, [{ kind: "object", id: 5 }]);
});
