/**
 * What the placement chat understands by itself: which furniture, where, and what
 * to do with it, remembered across messages so that it can ask for what is missing.
 * Pure functions (no store, no network), checked by dialog.test.mjs (npm test).
 *
 * Only a place in words it doesn't know is left to Module C's language model.
 */

export type Relation = "next_to" | "on" | "under";
export type TargetRef = { kind: "object" | "window" | "wall"; id: number } | { kind: "placed"; id: string };

export type DialogItem = {
  id: string;
  /** Module C's name for bundled furniture; null for the user's own. */
  asset: string | null;
  name: string;
  /** Small enough to go on or under other furniture. */
  small: boolean;
  /** W × D × H in cm, to answer with. */
  size?: string;
};
export type RoomInfo = {
  objects: { id: number; category: string; center: [number, number, number] }[];
  openings: { windows: [number, number][]; doors: [number, number][] };
  walls: number;
};
export type PlacedInfo = { objectId: string; itemId: string; name: string; where?: string; place?: Place };
export type Context = {
  items: DialogItem[];
  placed: PlacedInfo[];
  /** The object "it" means: the selected one, or the last one placed. */
  current: string | null;
  /** Null until the room's layout is known; `decide` says when it is needed. */
  room: RoomInfo | null;
};

/** Words for a place, before looking for it in the room. */
type Phrase = {
  text: string;
  categories: string[];
  itemIds: string[];
  kind: "thing" | "window" | "wall" | "door" | "any";
  relation?: Relation | "within";
  /** Said left, right, in front or behind, which can't be promised. */
  side?: boolean;
  number?: number;
  near?: Phrase;
};
export type Place = { targets: TargetRef[]; relation: Relation; text: string };

export type Task = {
  intent: "place" | "move";
  /** What to place: candidates until there is one. */
  itemIds: string[];
  /** What to move: candidates until there is one. */
  objectIds?: string[];
  phrase?: Phrase;
  place?: Place;
  /** The user asked whether it fits. */
  question?: boolean;
  /** Only find out whether it fits. */
  check?: boolean;
  /** The placed object this one takes the place of. */
  replace?: string;
  /** 把狗放到… moved the dog that was there; the user may have meant another one. */
  existing?: boolean;
  /** Something to tell along with the next reply. */
  note?: string;
};

/** A change to a placed object where it is; `by` in meters. Left and forward are as the user sees it. */
export type Adjust = { turn: number } | { shift: "up" | "down" | "left" | "right" | "forward" | "back" | "floor"; by: number }
  /** Away from a point of the scan (x, y) or a placed object. */
  | { away: [number, number] | string; from: string; by: number };

export type Fill =
  | { adjust: Adjust; objectIds: string[] }
  | { item: string }
  | { object: string }
  | { place: Place }
  | { relation: Relation }
  | { say: string }
  | { remove: string[] }
  | { relocate: string }
  | { tasks: Task[] }
  | { undo: true };
export type Choice = { label: string; fill: Fill };
export type Pending = { ask: "item" | "object" | "place" | "relation"; tasks: Task[]; choices: Choice[] };

export type Outcome =
  | { type: "say"; text: string; choices?: Choice[]; pending?: Pending | null }
  | { type: "run"; task: Task & { place: Place }; rest: Task[] }
  | { type: "model"; instruction: string; place: string; task: Task; rest: Task[] }
  | { type: "remove"; objectIds: string[] }
  | { type: "undo" }
  | { type: "adjust"; objectIds: string[]; adjust: Adjust }
  /**
   * Not sure what is meant: let the model read it, or just talk. Without it there is
   * `guess`, the best the rules can do, or else `text`.
   */
  | { type: "chat"; text: string; choices: Choice[]; pending: Pending | null; guess?: Outcome }
  /** Ask again with `room` filled in. */
  | { type: "need-room" };

// --- Words ------------------------------------------------------------------------

/** SpatialLM's categories: the name to show, then other ways to say it. */
const CATEGORIES: Record<string, string[]> = {
  sofa: ["沙發"],
  combination_sofa: ["組合沙發", "沙發"],
  chair: ["椅子", "椅"],
  dining_chair: ["餐椅", "椅子", "椅"],
  bar_chair: ["吧檯椅", "吧台椅", "椅子", "椅"],
  stool: ["凳子", "凳", "椅凳"],
  bed: ["床", "床鋪", "大床"],
  multifunctional_combination_bed: ["組合床", "床"],
  pillow: ["枕頭"],
  cushion: ["抱枕", "靠墊"],
  wardrobe: ["衣櫃", "衣櫥", "櫃子", "櫃"],
  nightstand: ["床頭櫃", "床邊櫃", "櫃子", "櫃"],
  tv_cabinet: ["電視櫃", "櫃子", "櫃"],
  wine_cabinet: ["酒櫃", "櫃子", "櫃"],
  bathroom_cabinet: ["浴櫃", "櫃子", "櫃"],
  shoe_cabinet: ["鞋櫃", "櫃子", "櫃"],
  entrance_cabinet: ["玄關櫃", "櫃子", "櫃"],
  decorative_cabinet: ["裝飾櫃", "櫃子", "櫃"],
  washing_cabinet: ["洗衣櫃", "櫃子", "櫃"],
  wall_cabinet: ["吊櫃", "壁櫃", "櫃子", "櫃"],
  sideboard: ["餐邊櫃", "櫃子", "櫃"],
  cupboard: ["櫥櫃", "碗櫃", "櫃子", "櫃"],
  bookcase: ["書櫃", "書架", "櫃子", "架子", "櫃"],
  coffee_table: ["茶几", "咖啡桌", "桌子", "桌"],
  dining_table: ["餐桌", "飯桌", "桌子", "桌"],
  dining_table_combination: ["餐桌椅組", "餐桌", "桌子", "桌"],
  leisure_table_and_chair_combination: ["休閒桌椅", "桌子", "桌"],
  side_table: ["邊桌", "小桌子", "桌子", "桌"],
  dressing_table: ["梳妝台", "化妝台", "化妝桌", "桌子", "桌"],
  desk: ["書桌", "電腦桌", "辦公桌", "桌子", "桌"],
  integrated_stove: ["集成灶", "爐子"],
  gas_stove: ["瓦斯爐", "爐子"],
  stove: ["爐子"],
  range_hood: ["抽油煙機"],
  "micro-wave_oven": ["微波爐"],
  sink: ["水槽"],
  hand_sink: ["洗手台"],
  refrigerator: ["冰箱"],
  shower: ["蓮蓬頭"],
  shower_room: ["淋浴間"],
  toilet: ["馬桶"],
  tub: ["浴缸"],
  illumination: ["燈", "燈具"],
  chandelier: ["吊燈", "燈"],
  "floor-standing_lamp": ["落地燈", "立燈", "燈"],
  wall_decoration: ["牆飾"],
  painting: ["畫", "掛畫", "畫框"],
  curtain: ["窗簾"],
  carpet: ["地毯", "地墊"],
  plants: ["植物", "盆栽"],
  potted_bonsai: ["盆栽", "植物"],
  tv: ["電視", "電視機"],
  computer: ["電腦"],
  air_conditioner: ["冷氣", "空調"],
  washing_machine: ["洗衣機"],
  clothes_rack: ["衣架", "衣帽架"],
  mirror: ["鏡子", "鏡"],
  bar: ["吧檯", "吧台"],
  screen: ["屏風", "螢幕"],
};
const FLAT = new Set(["carpet", "curtain", "painting", "wall_decoration", "mirror", "illumination", "chandelier",
  "air_conditioner", "tv", "pillow", "cushion"]);
const HOLLOW = new Set(["bed", "desk", "dining_table", "coffee_table", "side_table", "dressing_table"]);

export const categoryName = (category: string): string => CATEGORIES[category]?.[0] ?? category.replace(/_/g, " ");

/** Bundled furniture: its own names, then the general ones it goes by. */
const ITEM_WORDS: Record<string, string[]> = {
  white_bed: ["白色床", "白色的床", "白床", "白色大床", "white bed"],
  wood_bed: ["木床", "木頭床", "木頭的床", "木製床", "原木床", "wood bed", "wooden bed"],
  white_wardrobe: ["白色衣櫃", "白色的衣櫃", "白衣櫃", "白色櫃子", "white wardrobe"],
  wood_wardrobe: ["木衣櫃", "木頭衣櫃", "木頭的衣櫃", "木製衣櫃", "原木衣櫃", "木櫃", "wood wardrobe", "wooden wardrobe"],
  table_set: ["一桌四椅", "餐桌椅組", "桌椅組", "餐桌椅", "桌椅", "餐桌組", "餐桌", "桌子", "桌", "table and 4 chairs", "dining set"],
  office_chair: ["辦公椅", "電腦椅", "辦公室椅", "辦公室的椅子", "旋轉椅", "office chair"],
  single_chair: ["單椅", "單人椅", "single chair"],
  dog: ["狗", "狗狗", "小狗", "dog", "動物", "寵物", "擺飾", "裝飾品"],
  shark: ["鯊魚", "鯊魚模型", "鯊", "shark", "動物", "寵物", "擺飾", "裝飾品"],
};
/** General words, and the character that tells an item is one (for the user's own names too). */
const GENERAL: [string[], RegExp][] = [
  [["衣櫃", "衣櫥"], /衣[櫃櫥]/],
  [["櫃子", "櫃"], /[櫃櫥]/],
  [["床", "床鋪"], /床(?![頭邊])/],
  [["椅子", "椅"], /^(?!.*桌).*椅/],
  [["桌子", "桌"], /桌(?!.*椅)/],
  [["沙發"], /沙發/],
];
const DESCRIPTIONS: [RegExp, RegExp][] = [
  [/白/, /白/],
  [/木|原木|咖啡色|棕色|褐色/, /木/],
  [/辦公|電腦|有輪/, /辦公/],
];
const OTHER_COLORS = /(黑|紅|藍|綠|黃|粉|灰|紫|橘|金|銀)色?/;

const SIMPLIFIED: Record<string, string> = {
  柜: "櫃", 书: "書", 边: "邊", 鲨: "鯊", 鱼: "魚", 里: "裡", 裏: "裡", 删: "刪", 办: "辦", 单: "單", 电: "電", 脑: "腦",
  头: "頭", 画: "畫", 发: "發", 后: "後", 动: "動", 换: "換", 这: "這", 个: "個", 张: "張", 橱: "櫥", 墙: "牆", 间: "間",
  东: "東", 么: "麼", 还: "還", 复: "復", 转: "轉", 随: "隨", 决: "決", 饰: "飾", 宠: "寵", 帘: "簾", 户: "戶", 给: "給",
  没: "沒", 甚: "什", 摆: "擺", 调: "調", 门: "門", 颜: "顏", 说: "說", 过: "過", 进: "進", 儿: "兒", 们: "們", 哪: "哪",
  台: "台", 乌: "烏", 猫: "貓", 视: "視", 镜: "鏡", 净: "淨", 隐: "隱", 掉: "掉", 对: "對", 谢: "謝", 两: "兩", 只: "隻",
  兩: "兩", 帮: "幫", 几: "几",
};

export function normalize(text: string): string {
  return [...text.normalize("NFKC").toLowerCase()].map((c) => SIMPLIFIED[c] ?? c).join("").replace(/\s+/g, " ").trim();
}

type Entry = { itemIds: string[]; categories: string[]; kind: Phrase["kind"] };
type Lexicon = { words: Map<string, Entry>; longest: number };

function lexicon(items: DialogItem[]): Lexicon {
  const words = new Map<string, Entry>();
  const entry = (word: string) => {
    let e = words.get(word);
    if (!e) words.set(word, (e = { itemIds: [], categories: [], kind: "thing" }));
    return e;
  };
  const addItem = (word: string, id: string) => {
    const e = entry(word);
    if (word && !e.itemIds.includes(id)) e.itemIds.push(id);
  };
  for (const [category, names] of Object.entries(CATEGORIES)) for (const n of names) entry(n).categories.push(category);
  for (const it of items) {
    const name = normalize(it.name);
    if (!name) continue;
    if (it.asset) for (const w of ITEM_WORDS[it.asset] ?? []) addItem(w, it.id);
    // Of the user's own things with one name, the first (newest) counts.
    if (it.asset || !items.some((o) => o !== it && !o.asset && normalize(o.name) === name && items.indexOf(o) < items.indexOf(it))) {
      addItem(name, it.id);
      for (const [general, test] of GENERAL) if (test.test(name)) for (const w of general) addItem(w, it.id);
    }
  }
  for (const w of ["窗戶", "窗", "窗台", "落地窗"]) entry(w).kind = "window";
  for (const w of ["牆壁", "牆角", "牆", "角落", "牆面"]) entry(w).kind = "wall";
  for (const w of ["門口", "門", "房門"]) entry(w).kind = "door";
  words.delete("");
  return { words, longest: Math.max(...[...words.keys()].map((w) => w.length)) };
}

type Hit = { start: number; end: number; word: string; entry: Entry };

/** The known words in a text, the longest one wherever several start. */
function findHits(text: string, lex: Lexicon): Hit[] {
  const hits: Hit[] = [];
  for (let i = 0; i < text.length; ) {
    let found: Hit | null = null;
    for (let n = Math.min(lex.longest, text.length - i); n > 0 && !found; n--) {
      const word = text.slice(i, i + n);
      const entry = lex.words.get(word);
      if (!entry) continue;
      // "chair" isn't in "chairs2", nor "a" in "shark".
      if (/^[\w]/.test(word) && i > 0 && /[\w]/.test(text[i - 1])) continue;
      if (/[\w]$/.test(word) && /[\w]/.test(text[i + n] ?? "")) continue;
      found = { start: i, end: i + n, word, entry };
    }
    if (found) hits.push(found);
    i = found ? found.end : i + 1;
  }
  return hits;
}

// --- One clause ---------------------------------------------------------------------

const AFTER = /^\s*(?:(?:#|編號|id)\s*(\d+)\s*號?)?\s*的?\s*(旁邊|旁|附近|隔壁|邊邊|邊上|邊|前面|前方|前|後面|後方|左邊|左側|左|右邊|右側|右|上面|上方|上頭|上|下面|下方|底下|底|下|裡面|裡|內|中間|那邊|那裡|那兒|這邊)?/;
const BEFORE = /(靠近|靠著|緊靠|貼著|靠|放到|放在|放去|放進|擺到|擺在|移到|搬到|挪到|換到|改到|移去|移往|到|在|往|於)\s*(?:那|這)?一?(?:張|個|隻|台|座|面)?$/;
const NUMBER_BEFORE = /(?:#|編號|id)\s*(\d+)\s*號?\s*的?\s*$/;
const COUNT = /(兩|二|2|三|3|四|4)\s*(?:張|個|隻|把|座|組|台)(?:[^\s\d]{0,3}的)?$/;
const COUNTS: Record<string, number> = { 兩: 2, 二: 2, 2: 2, 三: 3, 3: 3, 四: 4, 4: 4 };
const ANYWHERE = /隨便|隨意|都可以|都行|都好|你決定|你選|幫我選|任意|哪裡都|哪都|無所謂/;

function relationOf(word: string | undefined): Pick<Phrase, "relation" | "side"> {
  if (!word) return {};
  if (/^上/.test(word)) return { relation: "on" };
  if (/^[下底]/.test(word)) return { relation: "under" };
  if (/^[裡內]/.test(word)) return { relation: "within" };
  return /^[前後左右中]/.test(word) ? { relation: "next_to", side: true } : { relation: "next_to" };
}

type ItemMention = { itemIds: string[]; categories: string[]; word: string; count: number; note?: string };
type Clause = { things: ItemMention[]; phrase?: Phrase };

function readClause(text: string, lex: Lexicon, items: DialogItem[], bareIsPlace: boolean): Clause {
  // Where something comes from doesn't matter: 從床上移到書桌旁邊.
  const t = text.replace(/從.*?(?=移|搬|挪|放|換)/, "");
  const hits = findHits(t, lex);
  const things: ItemMention[] = [];
  let phrase: Phrase | undefined;
  let near: Phrase | undefined;
  hits.forEach((h, i) => {
    const before = t.slice(i ? hits[i - 1].end : 0, h.start);
    const after = AFTER.exec(t.slice(h.end))!;
    const lead = BEFORE.exec(before.replace(NUMBER_BEFORE, ""))?.[1];
    const number = Number(after[1] ?? NUMBER_BEFORE.exec(before)?.[1] ?? NaN);
    const fixed = h.entry.kind !== "thing";
    if (after[2] || lead || fixed || (bareIsPlace && i === hits.length - 1 && !phrase)) {
      const p: Phrase = {
        text: h.word,
        categories: h.entry.categories,
        itemIds: narrow(h.entry.itemIds, before, items).ids,
        kind: h.entry.kind,
        ...(after[2] ? relationOf(after[2]) : lead && /[靠貼]/.test(lead) ? { relation: "next_to" as const } : {}),
        ...(Number.isNaN(number) ? {} : { number }),
        ...(near ? { near } : {}),
      };
      near = undefined;
      const next = hits[i + 1];
      if (next && /^[^，]{0,2}的(?:那|這)?一?[張個隻台]?$/.test(t.slice(h.end + (after[2] ? after[0].length : 0), next.start).padStart(1))) {
        near = p; // 靠窗的椅子, 書桌旁邊的地毯, 床旁邊的狗
      } else {
        phrase = p;
      }
    } else {
      near = undefined;
      const picked = narrow(h.entry.itemIds, before, items);
      const count = COUNTS[COUNT.exec(before)?.[1] ?? ""] ?? 1;
      things.push({ itemIds: picked.ids, categories: h.entry.categories, word: h.word, count, note: picked.note });
    }
  });
  if (!phrase && ANYWHERE.test(t)) phrase = { text: "", categories: [], itemIds: [], kind: "any", relation: "next_to" };
  return { things, phrase };
}

/** Candidates that match a description such as 白色的 in front of, or instead of, the name. */
function narrow(ids: string[], description: string, items: DialogItem[]): { ids: string[]; note?: string } {
  if (ids.length < 2) return { ids };
  const name = (id: string) => normalize(items.find((it) => it.id === id)?.name ?? "");
  for (const [said, means] of DESCRIPTIONS) {
    const match = ids.filter((id) => means.test(name(id)));
    if (said.test(description) && match.length) return { ids: match };
  }
  const color = OTHER_COLORS.exec(description)?.[1];
  if (!color) return { ids };
  const match = ids.filter((id) => name(id).includes(color));
  return match.length ? { ids: match } : { ids, note: `沒有${color}色的。` };
}

// --- A whole message ------------------------------------------------------------------

const REMOVE = /刪|移除|拿掉|拿走|移走|搬走|去掉|丟掉|丟了|清掉|清空|清除|撤掉|收起來|收掉|不要(?!放|擺|移|在).*了|\bremove\b|\bdelete\b/;
const MOVE = /移|搬|挪|換到|換個?(?:位置|地方)|改(?:放|擺)?(?:到|在)|\bmove\b/;
const EVERYTHING = /全部|所有|通通|全都|都刪|清空|每一?個/;
const UNDO = /復原|還原|上一步|取消剛剛|\bundo\b/;
const AGAIN = /^(?:那就?|就)?再(?:來|放|加|給我|要)?(?:個|隻|張|多)?(?:一|1)?(?:個|隻|張|次)?(?:一樣的|同樣的|相同的)?(?:吧|好了)?$|一樣的再來|(?:再|多).*(?:一樣|同樣)的/;
const REGRET = /後悔|^(?:不對|錯了|不是|弄錯了|放錯了?|搞錯了)[啊啦喔了]*$|剛[剛才]的?不算/;
const WRONG = /^(?:不對|不是|錯了|弄錯了|我是說|我是指|我說的是)[啊啦喔了]*[,，\s]*(?:我?(?:是|說的?是|要的是|指的是|要))?/;
const RESTART = /重來|重新(?:開始|來過|佈置|布置)|從頭(?:開始|來)/;
const IN_THE_WAY = /擋|礙|不要(?:放|擺)?在(?:這|那)|別(?:放|擺)?在(?:這|那)|卡住|太擠/;
const BOTH = /^(?:我)?(?:兩個|兩種|兩張|兩隻|通通|全部|都|三個)(?:都)?(?:要|放|來|好)?(?:吧)?$/;
const SIZE = /多大|多高|多寬|多長|多深|尺寸|大小/;
const FITS = /(?:放|塞|擺|裝)(?:不[放塞擺裝])?得下|夠不夠(?:大|放)|塞得進/;
const WHERE = /(?:呢|在哪裡?|去哪了?)$/;
const FACING = /面[向對]|朝[向著]/;
const CANCEL = /^我?(?:取消|算了|不用了?|不要了?|沒事了?|先不要|沒有了|不放了)[吧啊了。!]*$/;
const PUT = /放|擺|加|新增|要|想|來|給我|買|換成|有沒有|\bput\b|\bplace\b|\badd\b/;
const PUT_VERB = /(?:放|擺|加|新增)(?!哪|在哪|到哪|什麼)/;
const NEW_ONE = /再|改|換成|想|新增|加/;
const NOT_THERE = /不要(?:放|擺|在)|別(?:放|擺)|不放/;
const ASK_FITS = /嗎|能不能|可不可以|可以.*\?|放得下|放不放/;
const LIST_ROOM = /放了(?:什麼|哪些|啥)|(?:房間|臥室|客廳|這裡|裡面|現場|目前|現在|場景).*(?:有|放了).*(?:什麼|哪些|啥)/;
const LIST_ITEMS = /(?:可以|能|可).{0,3}(?:放|擺|加|選).{0,2}(?:什麼|哪些|啥)|(?:有|提供).{0,3}(?:哪些|什麼|啥).{0,3}(?:家具|傢俱|東西|物件|選|可以|能)|家具(?:清單|列表)|(?:哪些|什麼)(?:家具|傢俱)/;
const OPINION = /覺得|比較|為什麼|為何|多大|多高|多寬|尺寸|好看|好不好|太大|太小|適合|推薦|建議|喜歡|怎麼樣|如何/;
const HELLO = /^(?:你好|您好|嗨|哈囉|哈嘍|hi|hello|hey|help|幫助|說明|你是誰|你會什麼|你能做什麼|你可以做什麼|怎麼用|怎麼使用|要怎麼用)[啊呢呀嗎!?。~ ]*$/;
const THANKS = /謝|感恩|\bthanks?\b|^(?:好|好的|ok|讚|太好了|很好|不錯)[!。~了喔]*$/;
const YES = /^(?:好|好啊|好的|可以|對|是|是的|嗯|ok|yes|沒錯)[!。~啊]*$/;
const PRONOUN = /它|牠|這個|那個|這隻|那隻|這張|那張|剛剛|剛才|最後一?個/;
const ORDINAL = /^(?:我?要?選?)?第?\s*([一二三四五六1-6])\s*(?:個|張|隻|種|項)?(?:吧|好了)?$/;
const ORDINALS = "一二三四五六";
const CJK = /[一-鿿]/;

const item = (ctx: Context, id: string) => ctx.items.find((it) => it.id === id);
const itemName = (ctx: Context, id: string) => item(ctx, id)?.name ?? "這件家具";
const list = (names: string[]) =>
  names.length < 2 ? names.join("") : `${names.slice(0, -1).join("、")}和${names[names.length - 1]}`;

export const EXAMPLES: Choice[] = ["有哪些家具？", "房間裡有什麼？"].map((label) => ({ label, fill: { say: label } }));

/** What to do with a message, or with a tapped choice. */
export function decide(input: string | Fill, pending: Pending | null, ctx: Context): Outcome {
  return typeof input === "string" ? decideText(input, pending, ctx) : decideFill(input, pending, ctx);
}

function decideFill(fill: Fill, pending: Pending | null, ctx: Context): Outcome {
  if ("say" in fill) return decideText(fill.say, null, ctx);
  if ("adjust" in fill) return { type: "adjust", ...fill };
  if ("undo" in fill) return { type: "undo" };
  if ("remove" in fill) return { type: "remove", objectIds: fill.remove };
  if ("tasks" in fill) return advance(fill.tasks, ctx);
  if ("relocate" in fill) return advance([{ intent: "move", itemIds: [], objectIds: [fill.relocate] }], ctx);
  if (!pending?.tasks.length) return unknown(ctx);
  const [task, ...rest] = pending.tasks;
  if ("item" in fill) return advance([{ ...task, itemIds: [fill.item] }, ...rest], ctx);
  if ("object" in fill) return advance([{ ...task, objectIds: [fill.object] }, ...rest], ctx);
  if ("place" in fill) return advance([{ ...task, place: fill.place, phrase: undefined }, ...rest], ctx);
  if (task.place) return advance([{ ...task, place: { ...task.place, relation: fill.relation } }, ...rest], ctx);
  return advance([{ ...task, phrase: task.phrase && { ...task.phrase, relation: fill.relation } }, ...rest], ctx);
}

/** Words that say no more than the furniture, places and actions found around them. */
const FILLER = /[黑紅藍綠黃粉灰紫橘金銀白]色|換成(?:木頭?|木製)的?|有沒有|睡覺|可不可以|能不能|麻煩|請問|幫忙|幫我|一下|可以|想要|還是|比較|應該|覺得|好了|這個|那個|房間|裡面|旁邊|附近|上面|下面|底下|中間|前面|後面|左邊|右邊|一起|一點|地方|位置|隨便|隨意|都可以|你決定|公分|放到|放在|放進|新增|移到|搬到|換到|拿到|移動|進去|進來|過去|過來|東西|衣服|可愛|有趣|全部|所有|通通|公尺|[刪除掉拿走清空丟轉旋度圈升高抬降低遠近十百六七八九半點換成改朝]|[把將讓叫給請幫我你他它牠放擺移搬挪推拉加在到去來往向的了吧啊呢嗎喔哦耶呀那這就也再又還要想能會和跟與及有是好用從旁邊上下裡中前後左右一二兩三四五六1-9個隻張把座組台種件新多買丟躺坐站睡趴陪靠近]/g;

function leftOver(t: string, lex: Lexicon): number {
  let rest = t;
  for (const h of findHits(t, lex).reverse()) rest = `${rest.slice(0, h.start)} ${rest.slice(h.end)}`;
  return (rest.replace(FILLER, "").match(/[\u4e00-\u9fff]/g) ?? []).length;
}

/** What the model makes of a message. Empty: not said. */
export type Reading = {
  action: "chat" | "place" | "move" | "remove" | "swap" | "turn" | "up" | "down" | "undo" | "clear" | "ask_room";
  item: string;
  new_item: string;
  target: string;
  relation: string;
  reply: string;
};

/** The names the model may answer with for a place. */
export function targetNames(ctx: Context): string[] {
  const room = ctx.room ? ctx.room.objects.map((o) => categoryName(o.category)) : ["床", "書桌", "椅子", "衣櫃", "沙發"];
  return [...new Set([...room, "窗戶", "牆邊", ...ctx.placed.map((p) => p.name)])].slice(0, 59);
}

/**
 * Carries out a reading by saying it plainly to the rules, which check it like any
 * request. Null when it is just talk. Asked first: removing, since a misread would hurt, and
 * placing something the user (`said`) didn't name.
 */
export function fromReading(r: Reading, ctx: Context, said: string): Outcome | null {
  const it = r.item || "它";
  const plain = (text: string): Outcome => decideText(text, null, ctx, true);
  const at = r.target === "你決定" ? "隨便放" : r.target === "牆邊" ? "放到牆邊" : r.target ? `放到${r.target}${r.relation}` : "";
  const known = ctx.placed.some((p) => !r.item || p.name === r.item);
  // Moving what isn't there yet (讓鯊魚躺在床上) is placing it.
  switch (r.action === "move" && !known && ctx.items.some((i) => i.name === r.item) ? "place" : r.action) {
    case "place":
      return r.item ? offered(plain(`放一個${r.item}${at && `，${at}`}`)) : null;
    case "move":
      return known ? plain(`把${it}${at ? at.replace("放到", "移到").replace("隨便放", "換個位置隨便放") : "換個位置"}`) : absent();
    case "swap":
      if (known && r.new_item && r.new_item !== r.item) return plain(`把${it}換成${r.new_item}`);
      return !known && r.new_item ? plain(`放一個${r.new_item}${at && `，${at}`}`) : absent();
    case "turn":
      return known ? plain(`把${it}轉90度`) : absent();
    case "up":
    case "down":
      return known ? plain(`把${it}${r.action === "up" ? "升高" : "降低"}`) : absent();
    case "undo":
      return { type: "undo" };
    case "ask_room":
      return plain("房間裡有什麼");
    case "remove":
    case "clear": {
      const out = plain(r.action === "clear" ? "全部刪掉" : `把${it}刪掉`);
      if (out.type !== "remove") return out;
      const names = out.objectIds.map((id) => ctx.placed.find((p) => p.objectId === id)?.name ?? "").join("、");
      const choices: Choice[] = [{ label: "好，拿掉", fill: { remove: out.objectIds } }];
      return { type: "say", text: `要把${names}拿掉嗎？`, choices, pending: { ask: "object", tasks: [], choices } };
    }
    default:
      return null;
  }

  function absent(): Outcome {
    const mine = ctx.placed.length ? `你放進來的有${list([...new Set(ctx.placed.map((p) => p.name))])}。` : "目前還沒有放進任何家具。";
    return { type: "say", text: `${r.item ? `你還沒有放${r.item}進來。` : ""}${mine}`, choices: r.item ? [putChoice(r.item)] : EXAMPLES, pending: null };
  }
  function offered(out: Outcome): Outcome {
    const named = findHits(normalize(said), lexicon(ctx.items)).some((h) => h.entry.itemIds.some((id) => itemName(ctx, id) === r.item));
    if (named || out.type !== "run") return out;
    const choices: Choice[] = [
      { label: `好，放${r.item}`, fill: { tasks: [out.task] } },
      { label: "看其他家具", fill: { say: "有哪些家具？" } },
    ];
    const where = r.target && r.target !== "你決定" ? `在${out.task.place.text}` : "";
    return { type: "say", text: `可以${where}放${r.item}，要試試看嗎？`, choices, pending: { ask: "item", tasks: [], choices } };
  }
}

function decideText(raw: string, pending: Pending | null, ctx: Context, sure = false): Outcome {
  const out = readText(raw, pending, ctx);
  if (sure || out.type === "chat" || ["undo", "need-room", "adjust"].includes(out.type)) return out;
  const t = normalize(raw);
  if (pending || SURE.test(t) || !CJK.test(t)) return out;
  // One odd character is a slip; without any action word even that may change the meaning.
  const acts = PUT_VERB.test(t) || MOVE.test(t) || REMOVE.test(t);
  if (leftOver(t, lexicon(ctx.items)) <= (acts ? 1 : 0)) return out;
  return { ...unknown(ctx), guess: out };
}

function readText(raw: string, pending: Pending | null, ctx: Context): Outcome {
  const t = normalize(raw).replace(/[。!~]+$/, "");
  if (pending) {
    if (CANCEL.test(t)) return { type: "say", text: say(["好，先不放了。", "沒問題，那就先這樣。"]), pending: null };
    const choice = pickChoice(t, pending);
    if (choice) return decideFill(choice.fill, pending, ctx);
  } else if (CANCEL.test(t)) return { type: "say", text: "好的。", pending: null };
  if (UNDO.test(t)) return { type: "undo" };

  if (REGRET.test(t) && !pending) return { type: "undo" };
  if (RESTART.test(t) && ctx.placed.length) return { type: "remove", objectIds: ctx.placed.map((p) => p.objectId) };
  const current = ctx.placed.find((p) => p.objectId === ctx.current);
  if (AGAIN.test(t) && current && !pending) return advance([{ intent: "place", itemIds: [current.itemId] }], ctx);

  const lex = lexicon(ctx.items);
  const clauses = t.split(/[,。;!?、\n]|然後|接著|並且|還有|以及|(?<=.)再(?=把|放|擺|加)/).filter((c) => c.trim());
  const wantsPlace = pending?.ask === "place" || pending?.ask === "relation";
  const parsed = clauses.map((c) => readClause(c, lex, ctx.items, wantsPlace && !NEW_ONE.test(c) && !MOVE.test(c)));
  const things = parsed.flatMap((c) => c.things);
  const phrase = parsed.map((c) => c.phrase).findLast((p) => p);

  if (REMOVE.test(t)) return decideRemove(t, parsed, ctx);
  const followed = followUp(t, things, phrase, lex, pending, current, ctx);
  if (followed) return followed;
  const adjusted = decideAdjust(t, lex, ctx);
  if (adjusted) return adjusted;
  if (!things.length && !phrase) {
    if (HELLO.test(t)) {
      return {
        type: "say",
        text: say([
          "嗨！想幫房間添點什麼？直接說「我想放衣櫃」就可以，缺什麼我會再問你。",
          "你好！我可以幫你把家具放進房間、搬位置或拿掉。想從哪一件開始？",
        ]),
        choices: EXAMPLES,
        pending,
      };
    }
  }
  if (LIST_ITEMS.test(t) && !(LIST_ROOM.test(t) && !/可以|能/.test(t))) return listItems(ctx, phrase, t);
  if (LIST_ROOM.test(t)) return ctx.room ? listRoom(ctx) : { type: "need-room" };
  if (NOT_THERE.test(t) && phrase) {
    if (!pending) return { type: "say", text: "好，那裡不放。想放什麼、放在哪裡，可以直接告訴我。", pending: null };
    const [task, ...rest] = pending.tasks;
    return advance([{ ...task, phrase: undefined, place: undefined, note: "好，不放那裡。" }, ...rest], ctx);
  }
  const answersPlace = pending?.ask === "place" && pending.tasks.length > 0 && phrase && !things.length;
  if ((MOVE.test(t) && !answersPlace) || (phrase && !things.length && !pending && ctx.current && PRONOUN.test(t))) return decideMove(t, things, phrase, ctx);

  // An answer to the last question.
  if (pending?.tasks.length) {
    const [task, ...rest] = pending.tasks;
    if (pending.ask === "item" && BOTH.test(t)) {
      return advance([...task.itemIds.slice(0, 4).map((id) => ({ ...task, itemIds: [id] })), ...rest], ctx);
    }
    if (pending.ask === "item") {
      const ids = things[0]?.itemIds.filter((id) => task.itemIds.includes(id)) ?? [];
      const described = ids.length ? { ids } : describedItems(t, task.itemIds, ctx);
      const found = ids.length ? narrow(ids, t, ctx.items).ids : ANYWHERE.test(t) ? task.itemIds.slice(0, 1) : described.ids;
      const place = phrase && phrase.kind !== "any" ? { phrase, place: undefined } : {};
      if (found.length && (!things.length || ids.length)) {
        if (found.length > 1 && OPINION.test(t)) return chat(pending, ctx);
        return advance([{ ...task, ...place, itemIds: found }, ...rest], ctx);
      }
      if (!things.length && !described.note && !ORDINAL.test(t)) return chat(pending, ctx);
      if (!things.length) return advance([{ ...task, ...place, note: described.note ?? "我沒聽懂是哪一個。" }, ...rest], ctx);
    } else if (pending.ask === "object") {
      const ids = (task.objectIds ?? []).filter((id) => {
        const p = ctx.placed.find((o) => o.objectId === id);
        return p && (things.some((m) => m.itemIds.includes(p.itemId)) || (phrase && p.where?.includes(phrase.text)));
      });
      if (ids.length) return advance([{ ...task, objectIds: ids }, ...rest], ctx);
    } else if (phrase && !things.length) {
      return advance([{ ...task, phrase, place: undefined }, ...rest], ctx);
    } else if (!things.length) {
      const relation = relationOf(AFTER.exec(t.replace(/^(?:放|擺|就|在)+/, ""))?.[2]).relation;
      if (pending.ask === "relation" && relation) {
        if (relation !== "within" && task.place) return decideFill({ relation }, pending, ctx);
        if (task.phrase) return advance([{ ...task, phrase: { ...task.phrase, relation } }, ...rest], ctx);
      }
      if (THANKS.test(t)) return advance([task, ...rest], ctx);
      const place = t.replace(/^(?:請|幫我|把它|我想|我要|就|放到|放在|放|擺到|擺在|擺|在|到)+/, "").replace(/[吧喔啊呢]+$/, "");
      if (task.intent === "place" && place.length > 2 && /旁|邊|上|下|地方|附近|面/.test(place)) return askModel(task, place, rest, ctx);
      return chat(pending, ctx);
    }
  }

  if (OPINION.test(t) && !phrase && !PUT_VERB.test(t)) return chat(null, ctx, things);

  const placeable = things.filter((m) => m.itemIds.length);
  if (!placeable.length && !things.length) {
    // 我要坐的, 有沒有可以睡覺的
    const use = /要|想|需要|有沒有|有什麼|給我|放|來/.test(t) ? USES.find(([said]) => said.test(t)) : undefined;
    const itemIds = use ? ctx.items.filter((it) => use[1].test(normalize(it.name))).map((it) => it.id) : [];
    if (itemIds.length) return advance([{ intent: "place", itemIds, phrase }], ctx);
  }
  if (!placeable.length) {
    const wanted = things[0]?.word ?? (phrase ? undefined : /(?:放|擺|加|新增)(?:上|入|進)?(?:一|兩)?[個張隻台把盆]?([\u4e00-\u9fff]{1,6})$/.exec(t)?.[1]);
    if (wanted && PUT.test(t)) {
      return {
        type: "say",
        text: `目前沒有${wanted}可以放。可以在 Furniture 分頁用照片產生一個，或選現有的家具：`,
        choices: itemChoices(ctx, phrase),
        pending: null,
      };
    }
    if (phrase && phrase.kind !== "any") return listItems(ctx, phrase, t);
    if (THANKS.test(t)) return { type: "say", text: say(["不客氣！還想放什麼就告訴我。", "不會～還要再添點什麼嗎？", "小事！有想調整的再跟我說。"]), pending: null };
    return unknown(ctx);
  }

  const tasks: Task[] = [];
  for (const clause of parsed) {
    const fresh = clause.things.filter((m) => m.itemIds.length).flatMap((m) =>
      Array.from({ length: m.count }, (): Task => ({
        ...alreadyThere(t, m, ctx), phrase: clause.phrase, note: m.note, question: ASK_FITS.test(t), check: FITS.test(t),
      })));
    if (fresh.length) tasks.push(...fresh);
    else if (clause.phrase) for (const task of tasks) task.phrase ??= clause.phrase;
  }
  // 狗和鯊魚放到床旁邊 is split at 、 or 還有 too: earlier ones share the place.
  for (let i = tasks.length - 2; i >= 0; i--) if (!CLAUSE_PUTS(clauses, i)) tasks[i].phrase ??= tasks[i + 1].phrase;
  // English, or a place in other words: the model may know what is meant.
  if (tasks.length === 1 && tasks[0].check && !tasks[0].phrase) {
    tasks[0].phrase = { text: "", categories: [], itemIds: [], kind: "any", relation: "next_to" };
  }
  if (tasks.length === 1 && tasks[0].itemIds.length === 1 && !tasks[0].phrase) {
    const where = /(?:放到|放在|擺到|擺在|放去|放進|到|在)(?!房|臥|客|這|哪|裡|我)([^,。?!]{3,})/.exec(t)?.[1];
    if (where && !ASK_FITS.test(t)) return askModel(tasks[0], where.replace(/[吧喔啊呢]+$/, ""), [], ctx);
    if (!CJK.test(t) && /\b(?:on|under|next|beside|near|by|below)\b/.test(t)) {
      return { type: "model", instruction: raw.trim(), place: "", task: tasks[0], rest: [] };
    }
  }
  return advance(tasks, ctx);
}

/** 把狗放到… with a dog in the room is about that dog; 放一隻狗 is about another. */
function alreadyThere(t: string, m: ItemMention, ctx: Context): Pick<Task, "intent" | "itemIds" | "objectIds" | "existing"> {
  const ids = ctx.placed.filter((p) => m.itemIds.includes(p.itemId)).map((p) => p.objectId);
  const definite = /[把將讓叫]|覺得|應該|^[^放擺加要]*(?:坐|躺|站|睡|趴)/.test(t) && !/再|另|新|多放/.test(t) && m.count === 1;
  const one = new RegExp(`(?:一|1)(?:個|隻|張|座|組|台)[^，]{0,4}${m.word}`).test(t);
  if (!ids.length || !definite || one || FITS.test(t)) return { intent: "place", itemIds: m.itemIds };
  return { intent: "move", itemIds: [], objectIds: ids, existing: true };
}

/** What people say about the last thing done, or a placed object, without naming an action. */
function followUp(
  t: string,
  things: ItemMention[],
  phrase: Phrase | undefined,
  lex: Lexicon,
  pending: Pending | null,
  current: PlacedInfo | undefined,
  ctx: Context,
): Outcome | null {
  const named = ctx.placed.filter((p) => things.some((m) => m.itemIds.includes(p.itemId)));
  // 把衣櫃換成木頭的, 換成辦公椅
  const swap = /^(.*?)(?:換成|改成|換)(?!到|個位置|個?地方|位置)(.+)$/.exec(t);
  if (swap) {
    const said = readClause(swap[1], lex, ctx.items, false).things;
    const old = said.length ? ctx.placed.filter((p) => said.some((m) => m.itemIds.includes(p.itemId))) : current ? [current] : [];
    if (old.length) {
      const same = GENERAL.find(([, test]) => test.test(normalize(old[0].name)));
      const kin = ctx.items.filter((it) => it.id !== old[0].itemId && same?.[1].test(normalize(it.name))).map((it) => it.id);
      const wanted = readClause(swap[2], lex, ctx.items, false).things.find((m) => m.itemIds.length)?.itemIds;
      const described = narrow([...kin, old[0].itemId], swap[2], ctx.items).ids.filter((id) => kin.includes(id));
      const ids = (wanted ?? (described.length ? described : kin)).filter((id) => id !== old[0].itemId);
      if (ids.length) {
        return advance([{ intent: "place", itemIds: ids, replace: old[0].objectId, ...(phrase ? { phrase } : { place: old[0].place }) }], ctx);
      }
    } else if (said.length) {
      const scanned = said[0].categories.length > 0;
      const ids = readClause(swap[2], lex, ctx.items, false).things.find((m) => m.itemIds.length)?.itemIds;
      if (ids) {
        return advance([{ intent: "place", itemIds: ids, note: scanned ? `原本的${said[0].word}是掃描的，拿不掉，只能另外放。` : undefined }], ctx);
      }
    }
  }
  // 不對，是書桌
  if (WRONG.test(t) && !pending && current) {
    const where = readClause(t.replace(WRONG, ""), lex, ctx.items, true).phrase;
    if (where) {
      const relation = where.relation ?? current.place?.relation;
      return advance([{ intent: "move", itemIds: [], objectIds: [current.objectId], phrase: { ...where, relation } }], ctx);
    }
  }
  // 狗離床遠一點, 狗太靠近床了
  const away = /(?:離|太靠近|太貼近|太貼|太近)(.+?)(?:太近|遠一?點|遠些|遠|了|$)/.exec(t);
  if (away && (/遠|太/.test(t))) {
    const mark = readClause(away[1], lex, ctx.items, true).phrase;
    const self = readClause(t.slice(0, away.index), lex, ctx.items, false).things;
    const ids = meantObjects(t, self, ctx);
    if (mark && ids.length === 1) {
      if (!ctx.room) return { type: "need-room" };
      const object = ctx.room.objects.find((o) => mark.categories.includes(o.category));
      const other = ctx.placed.find((p) => mark.itemIds.includes(p.itemId) && p.objectId !== ids[0]);
      const point = object ? ([object.center[0], object.center[1]] as [number, number]) : other?.objectId;
      if (point) return { type: "adjust", objectIds: ids, adjust: { away: point, from: mark.text, by: 0.3 } };
    }
  }
  if (FACING.test(t) && (named.length || (!things.length && current))) return facing();
  if (IN_THE_WAY.test(t) && !TURN.test(t) && (!phrase || phrase.kind === "door") && !pending && (named.length || (!things.length && current))) {
    return advance([{ intent: "move", itemIds: [], objectIds: named.length ? named.map((p) => p.objectId) : [current!.objectId] }], ctx);
  }
  if (SIZE.test(t)) {
    const ids = things.length ? things.flatMap((m) => m.itemIds) : pending?.ask === "item" ? pending.tasks[0]?.itemIds ?? [] : current ? [current.itemId] : [];
    const sizes = [...new Set(ids)].flatMap((id) => {
      const it = item(ctx, id);
      return it?.size ? [`${it.name}是 ${it.size} 公分`] : [];
    });
    if (sizes.length) {
      const choices = pending?.choices ?? (things.length ? ids.slice(0, 3).map((id) => putChoice(itemName(ctx, id))) : []);
      return { type: "say", text: `${sizes.slice(0, 4).join("，")}（寬 × 深 × 高）。`, choices, pending };
    }
  }
  // 衣櫃呢? 狗在哪
  if (!pending && !phrase && named.length && WHERE.test(t) && !PUT_VERB.test(t)) {
    const where = objectLabels(ctx, named.map((p) => p.objectId)).map((l) => l.label);
    const choices: Choice[] = named.length > 1 ? [] : [
      { label: "換個地方", fill: { relocate: named[0].objectId } },
      { label: "刪掉", fill: { remove: [named[0].objectId] } },
    ];
    return { type: "say", text: `你放進來的有${list(where)}。`, choices, pending: null };
  }
  return null;
}

/** What furniture is for, when it isn't named. */
const USES: [RegExp, RegExp][] = [
  [/坐/, /椅(?!組)/],
  [/睡|躺/, /床(?![頭邊])/],
  [/(?:收|放|掛|裝).{0,2}(?:衣服|衣物|外套)|收納/, /[櫃櫥]/],
  [/吃飯|用餐|聚餐/, /一桌|餐桌/],
  [/讀書|唸書|念書|看書|工作|上班|寫功課/, /辦公椅|書桌/],
  [/可愛|療癒|有趣|好玩|小朋友|小孩/, /狗|鯊魚/],
];

const facing = (): Outcome => ({
  type: "say", text: "我分不出家具的正面是哪一邊，請直接跟我說轉幾度，例如「左轉 90 度」。", pending: null,
});

/** Whether a clause says to put something somewhere by itself. */
const CLAUSE_PUTS = (clauses: string[], i: number) => /放|擺/.test(clauses[i] ?? "");

function askModel(task: Task, place: string, rest: Task[], ctx: Context): Outcome {
  if (!ctx.room) return { type: "need-room" };
  if (task.itemIds.length !== 1) return advance([task, ...rest], ctx);
  return { type: "model", instruction: `把${itemName(ctx, task.itemIds[0])}放到${place}`, place, task, rest };
}

function pickChoice(t: string, pending: Pending): Choice | undefined {
  const { choices } = pending;
  if (/^好，/.test(choices[0]?.label ?? "") && YES.test(t)) return choices[0];
  const exact = choices.find((c) => normalize(c.label) === t);
  if (exact) return exact;
  if (choices.length === 1 && YES.test(t)) return choices[0];
  const n = ORDINAL.exec(t)?.[1];
  if (!n) return undefined;
  return choices[(ORDINALS.includes(n) ? ORDINALS.indexOf(n) : Number(n) - 1)];
}

function describedItems(t: string, ids: string[], ctx: Context): { ids: string[]; note?: string } {
  const picked = narrow(ids, t, ctx.items);
  if (picked.note || picked.ids.length < ids.length) return picked.note ? { ids: [], note: picked.note } : picked;
  const word = t.replace(/^(?:我|要|想|選|那|就|放|用)+|的|那個|這個|好了|吧|個$/g, "").trim();
  return { ids: word ? ids.filter((id) => normalize(itemName(ctx, id)).includes(word)) : [] };
}

// --- Filling in what is missing -----------------------------------------------------------

/** Takes the first task as far as it goes: ready to run, or a question about what is missing. */
export function advance(tasks: Task[], ctx: Context): Outcome {
  const [task, ...rest] = tasks;
  if (!task) return unknown(ctx);
  const note = task.note ?? "";
  const clean: Task = { ...task, note: undefined };
  const ask = (kind: Pending["ask"], text: string, choices: Choice[], t: Task = clean): Outcome => ({
    type: "say", text: note + text, choices, pending: { ask: kind, tasks: [{ ...t, question: undefined }, ...rest], choices },
  });

  if (task.intent === "move" && task.objectIds!.length !== 1) {
    return ask("object", "要移動哪一個？", objectChoices(ctx, task.objectIds!));
  }
  if (task.intent === "place" && task.itemIds.length !== 1) {
    const names = task.itemIds.slice(0, 6).map((id) => itemName(ctx, id));
    return ask("item", task.question && !note ? `可以！有${list(names)}，要放哪一個？`
      : say([`有${list(names)}，要放哪一個？`, `我這邊有${list(names)}，你喜歡哪一個？`, `${list(names)}，你想要哪一個？`]),
      task.itemIds.slice(0, 6).map((id) => ({ label: itemName(ctx, id), fill: { item: id } })));
  }
  if (task.place) return { type: "run", task: { ...clean, place: task.place, note }, rest };
  if (!ctx.room) return { type: "need-room" };

  const self = task.objectIds?.[0];
  const itemId = self ? ctx.placed.find((p) => p.objectId === self)?.itemId : task.itemIds[0];
  const name = itemName(ctx, itemId ?? "");
  const small = item(ctx, itemId ?? "")?.small ?? false;
  const where = (text: string): Outcome => {
    const choices = placeChoices(ctx, small, self);
    const examples = choices.slice(0, 2).map((c) => c.label).join("、");
    return ask("place", `${text}${examples ? `例如${examples}。` : ""}`, choices, { ...clean, phrase: undefined });
  };
  const { phrase } = task;
  if (!phrase) {
    if (task.intent === "move") return where(say([`${name}要移到哪裡？`, `好，${name}想搬去哪裡？`]));
    if (note) return where(`${name}要放在哪裡？`);
    if (task.question) return where(`可以！${name}要放在哪裡？`);
    return where(say([`${name}要放在哪裡？`, `好啊，${name}想放哪裡？`, `沒問題！${name}放哪裡好呢？`]));
  }

  if (phrase.kind === "door") return where("放在門口會擋住門，換個地方好嗎？");
  if (phrase.kind === "window" && !ctx.room.openings.windows.length) return where(`這個房間沒有找到窗戶。${name}要放在哪裡？`);
  if (phrase.kind === "any") return ready(anywhere(ctx, self));
  if (phrase.kind === "window" || phrase.kind === "wall") {
    const count = phrase.kind === "window" ? ctx.room.openings.windows.length : ctx.room.walls;
    const targets = Array.from({ length: Math.min(count, 12) }, (_, id) => ({ kind: phrase.kind as "window" | "wall", id }));
    return ready({ targets, relation: "next_to", text: phrase.kind === "window" ? "窗戶旁邊" : "牆邊" });
  }

  let objects = ctx.room.objects.filter((o) => phrase.categories.includes(o.category));
  let placed = ctx.placed.filter((p) => phrase.itemIds.includes(p.itemId) && p.objectId !== self);
  if (!objects.length && !placed.length) return where(`這個房間裡沒有${phrase.text}。${name}要放在哪裡？`);
  if (phrase.number !== undefined) {
    const match = objects.filter((o) => o.id === phrase.number);
    if (!match.length) {
      const some = objects.slice(0, 4).map((o) => `#${o.id}`).join("、");
      return where(`沒有編號 ${phrase.number} 的${phrase.text}${some ? `，有的是 ${some}` : ""}。${name}要放在哪裡？`);
    }
    [objects, placed] = [match, []];
  }
  if (phrase.near && objects.length > 1) {
    const closest = nearest(objects, phrase.near, ctx.room);
    if (closest) [objects, placed] = [[closest], []];
  }

  const relation = phrase.relation ?? (small && objects.length ? undefined : "next_to");
  if (relation === undefined) {
    const under = objects.some((o) => HOLLOW.has(o.category));
    return ask("relation", `要放在${phrase.text}的旁邊${under ? "、上面還是底下" : "還是上面"}？`, [
      { label: `${phrase.text}旁邊`, fill: { relation: "next_to" } },
      { label: `${phrase.text}上面`, fill: { relation: "on" } },
      ...(under ? [{ label: `${phrase.text}底下`, fill: { relation: "under" as const } }] : []),
    ]);
  }
  if (relation === "within") {
    return ask("relation", `掃描看不到${phrase.text}裡面，所以沒辦法放進去。放在旁邊好嗎？`, [
      { label: `${phrase.text}旁邊`, fill: { relation: "next_to" } },
    ]);
  }
  if (relation !== "next_to") {
    if (!objects.length) {
      return ask("relation", `${placed[0].name}是後來放進來的，目前只能放在它旁邊，好嗎？`, [
        { label: `${phrase.text}旁邊`, fill: { relation: "next_to" } },
      ]);
    }
    placed = [];
  }

  const options: { label: string; ref: TargetRef }[] = [
    ...describe(objects, ctx.room).map(({ id, label }) => ({ label, ref: { kind: "object" as const, id } })),
    ...placed.map((p) => ({ label: `放進來的${p.name}`, ref: { kind: "placed" as const, id: p.objectId } })),
  ];
  const suffix = RELATION_NAMES[relation];
  if (options.length === 1) {
    const only = objects.length ? categoryName(objects[0].category) : placed[0].name;
    return ready({ targets: [options[0].ref], relation, text: only + suffix });
  }
  const shown = options.slice(0, 4);
  const choices: Choice[] = shown.map((o) => ({ label: o.label, fill: { place: { targets: [o.ref], relation, text: o.label + suffix } } }));
  choices.push({
    label: "都可以",
    fill: { place: { targets: options.slice(0, 12).map((o) => o.ref), relation, text: phrase.text + suffix } },
  });
  return ask("place", `這裡有 ${options.length} 個${phrase.text}，要放在哪一個的${suffix}？`, choices);

  function ready(place: Place): Outcome {
    const side = phrase?.side ? "我還不能指定前後左右或中間，先放在旁邊。" : "";
    return { type: "run", task: { ...clean, phrase: undefined, place, note: note + side }, rest };
  }
}

/** Says the same thing in different words. */
export const voice = { random: Math.random };
export const say = (ways: string[]): string => ways[Math.floor(voice.random() * ways.length)];

export const RELATION_NAMES: Record<Relation, string> = { next_to: "旁邊", on: "上面", under: "底下" };

function nearest(objects: RoomInfo["objects"], near: Phrase, room: RoomInfo) {
  const marks: [number, number][] =
    near.kind === "window" ? room.openings.windows
    : near.kind === "door" ? room.openings.doors
    : room.objects.filter((o) => near.categories.includes(o.category)).map((o) => [o.center[0], o.center[1]]);
  if (!marks.length) return undefined;
  const distance = (o: RoomInfo["objects"][number]) =>
    Math.min(...marks.map(([x, y]) => Math.hypot(o.center[0] - x, o.center[1] - y)));
  return [...objects].sort((a, b) => distance(a) - distance(b))[0];
}

/** Names to tell several of a kind apart: by what stands closest, else by number. */
function describe(objects: RoomInfo["objects"], room: RoomInfo): { id: number; label: string }[] {
  if (objects.length === 1) return [{ id: objects[0].id, label: categoryName(objects[0].category) }];
  const count = new Map<string, number>();
  for (const o of room.objects) count.set(o.category, (count.get(o.category) ?? 0) + 1);
  const marks = [
    ...room.objects.filter((o) => count.get(o.category) === 1 && !objects.includes(o))
      .map((o) => ({ name: categoryName(o.category), at: o.center })),
    ...(room.openings.windows.length === 1 ? [{ name: "窗戶", at: room.openings.windows[0] }] : []),
  ];
  const labels = objects.slice(0, 12).map((o) => {
    const name = categoryName(o.category);
    const mark = marks
      .map((m) => ({ ...m, d: Math.hypot(o.center[0] - m.at[0], o.center[1] - m.at[1]) }))
      .sort((a, b) => a.d - b.d)[0];
    return { id: o.id, name, label: mark ? `靠近${mark.name}的${name}` : `${name} #${o.id}` };
  });
  return labels.map(({ id, name, label }) => ({
    id, label: labels.filter((l) => l.label === label).length > 1 ? `${name} #${id}` : label,
  }));
}

/** Places worth offering, without checking yet whether there is room. */
function placeChoices(ctx: Context, small: boolean, self?: string): Choice[] {
  const room = ctx.room!;
  const choices: Choice[] = [];
  const kinds = new Set<string>();
  for (const category of ["bed", "desk", "sofa", "dining_table", "bookcase", "nightstand", "wardrobe", "chair"]) {
    const same = room.objects.filter((o) => o.category === category);
    if (!same.length || kinds.size === 3) continue;
    kinds.add(category);
    const targets = same.slice(0, 12).map((o) => ({ kind: "object" as const, id: o.id }));
    const add = (relation: Relation) => {
      const text = categoryName(category) + RELATION_NAMES[relation];
      choices.push({ label: text, fill: { place: { targets, relation, text } } });
    };
    add("next_to");
    if (small && category === "bed") add("on");
  }
  if (room.openings.windows.length) {
    const targets = room.openings.windows.slice(0, 12).map((_, id) => ({ kind: "window" as const, id }));
    choices.push({ label: "窗戶旁邊", fill: { place: { targets, relation: "next_to", text: "窗戶旁邊" } } });
  }
  return [...choices, { label: "你決定", fill: { place: anywhere(ctx, self) } }];
}

function anywhere(ctx: Context, self?: string): Place {
  const room = ctx.room!;
  const targets: TargetRef[] = [
    ...room.objects.filter((o) => !FLAT.has(o.category)).slice(0, 6).map((o) => ({ kind: "object" as const, id: o.id })),
    ...Array.from({ length: Math.min(room.walls, 4) }, (_, id) => ({ kind: "wall" as const, id })),
  ];
  for (const p of ctx.placed) if (!targets.length && p.objectId !== self) targets.push({ kind: "placed", id: p.objectId });
  return { targets, relation: "next_to", text: "這個房間" };
}

/** A place the service says has room. */
export function checkedPlace(at: { id: number | string; category: string; relation: Relation }): Choice {
  const [kind, index] = typeof at.id === "string" ? at.id.split(":") : ["object", at.id];
  const text = targetName(at.category) + (kind === "wall" ? "" : RELATION_NAMES[at.relation]);
  return { label: text, fill: { place: { targets: [{ kind: kind as "object", id: Number(index) }], relation: at.relation, text } } };
}

export const targetName = (category: string): string =>
  category === "window" ? "窗戶" : category === "wall" ? "牆邊" : categoryName(category);

// --- Placed objects and lists ----------------------------------------------------------------

function objectChoices(ctx: Context, ids: string[]): Choice[] {
  return objectLabels(ctx, ids).slice(0, 6).map(({ id, label }) => ({ label, fill: { object: id } }));
}

function objectLabels(ctx: Context, ids: string[]): { id: string; label: string }[] {
  const labels = ids.flatMap((id) => {
    const p = ctx.placed.find((o) => o.objectId === id);
    return p ? [{ id, label: p.where ? `${p.where}的${p.name}` : p.name }] : [];
  });
  return labels.map((l, i) => {
    const same = labels.filter((o) => o.label === l.label);
    return same.length > 1 ? { ...l, label: `第 ${same.indexOf(l) + 1} 個${l.label}` } : labels[i];
  });
}

/** The placed objects a message means: by name, or "it". */
function meantObjects(t: string, things: ItemMention[], ctx: Context): string[] {
  const named = ctx.placed.filter((p) => things.some((m) => m.itemIds.includes(p.itemId)));
  if (things.length) return named.map((p) => p.objectId);
  const current = ctx.placed.find((p) => p.objectId === ctx.current);
  if (current) return [current.objectId];
  return ctx.placed.length === 1 || PRONOUN.test(t) ? ctx.placed.slice(-1).map((p) => p.objectId) : ctx.placed.map((p) => p.objectId);
}

/** Why a named thing isn't among the placed ones. */
function notPlaced(things: ItemMention[], verb: string, ctx: Context): string {
  const word = things[0]?.word;
  const scanned = ctx.room?.objects.some((o) => things[0]?.categories.includes(o.category));
  const mine = ctx.placed.length ? `你放進來的有${list([...new Set(ctx.placed.map((p) => p.name))])}。` : "目前還沒有放進任何家具。";
  if (scanned) return `${word}是房間掃描裡原本就有的，不能${verb}，只能${verb}你放進來的家具。${mine}`;
  return `${word ? `你還沒有放${word}進來。` : ""}${mine}`;
}

function decideRemove(t: string, parsed: Clause[], ctx: Context): Outcome {
  // 把床刪掉 may mean the 床旁邊 of a place in general; only what is named as a thing counts.
  const things = parsed.flatMap((c) => c.things);
  const near = parsed.map((c) => c.phrase).find((p) => p);
  if (!things.length && near && near.kind === "thing") things.push({ ...near, word: near.text, count: 1 });
  if (!ctx.placed.length || (things.length && !meantObjects(t, things, ctx).length)) {
    if (things.length && !ctx.room) return { type: "need-room" };
    return { type: "say", text: notPlaced(things, "刪除", ctx), pending: null };
  }
  const ids = !things.length && EVERYTHING.test(t) ? ctx.placed.map((p) => p.objectId) : meantObjects(t, things, ctx);
  if (ids.length === 1 || EVERYTHING.test(t)) return { type: "remove", objectIds: ids };
  // Each named once: 把狗和鯊魚刪掉.
  if (things.length > 1 && things.every((m) => ctx.placed.filter((p) => m.itemIds.includes(p.itemId)).length < 2)) {
    return { type: "remove", objectIds: ids };
  }
  const choices: Choice[] = objectLabels(ctx, ids).slice(0, 6).map(({ id, label }) => ({ label, fill: { remove: [id] } }));
  choices.push({ label: "全部刪掉", fill: { remove: ids } });
  return { type: "say", text: "要刪掉哪一個？", choices, pending: { ask: "object", tasks: [], choices } };
}

const SHIFTS: [Extract<Adjust, { shift: string }>["shift"], RegExp][] = [
  ["floor", /(?:放|移|降|回|搬|落)?(?:回|到|在)?(?:地上|地板上?|地面上?)|落地/],
  ["up", /(?:往|向|朝)上(?:面|方)?(?:移動?|搬|抬|挪|升|拉)?|(?:抬|升|調|移|搬|拿|放)(?:高|上去)|抬起來?|上[移升]|[高上]一?點/],
  ["down", /(?:往|向|朝)下(?:面|方)?(?:移動?|搬|挪|降|拉)?|(?:降|調|移|搬|放)(?:低|下[來去])|下[移降]|[低下]一?點/],
  ["left", /(?:往|向|朝)左(?:邊|側)?(?:移動?|搬|挪|推|拉)?|左移|左邊?一?點/],
  ["right", /(?:往|向|朝)右(?:邊|側)?(?:移動?|搬|挪|推|拉)?|右移|右邊?一?點/],
  ["forward", /(?:往|向|朝)(?:前|裡)面?(?:移動?|搬|挪|推|拉)?|前移|前面?一?點|(?:推|移)遠|遠一?點/],
  ["back", /(?:往|向|朝)(?:後|外)面?(?:移動?|搬|挪|推|拉)?|後[移退]|後面?一?點|過來一?點|近一?點/],
];
const TURN = /(?:旋轉|轉動|轉向|轉方向|轉個方向|轉|旋)/;
const CLOCKWISE = /順時|右/;
const DIGITS: Record<string, number> = { 一: 1, 二: 2, 兩: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9 };

/** 90, 九十, 四十五 or 一百八十 before a unit. */
function amount(t: string, unit: string): number | undefined {
  const said = new RegExp(`(\\d+(?:\\.\\d+)?|[一二兩三四五六七八九十百半]+)\\s*(?:${unit})`).exec(t)?.[1];
  if (!said) return undefined;
  if (/^\d/.test(said)) return Number(said);
  if (said === "半") return 0.5;
  const [hundreds, tail] = said.includes("百") ? said.split("百") : ["", said];
  const [tens, ones] = tail.includes("十") ? tail.split("十") : ["0", tail];
  return (hundreds ? DIGITS[hundreds] ?? 0 : 0) * 100 + (tens === "" ? 1 : DIGITS[tens] ?? 0) * 10 + (DIGITS[ones] ?? 0);
}

/** 轉 90 度, 往上 20 公分, 左邊一點: changes a placed object where it is. */
function decideAdjust(raw: string, lex: Lexicon, ctx: Context): Outcome | null {
  const t = raw.replace(/旋轉椅/g, "辦公椅");
  let adjust: Adjust;
  let rest: string;
  if (TURN.test(t)) {
    const turns = amount(t, "圈");
    const degrees = amount(t, "度|°") ?? (turns !== undefined ? turns * 360 : /轉身|轉過[來去]|反過來/.test(t) ? 180 : 90);
    adjust = { turn: CLOCKWISE.test(t) ? -degrees : degrees };
    rest = t.replace(/(?:往|向|朝)?[左右](?:邊)?|順時針?|逆時針?|轉身|轉過[來去]/g, "").replace(TURN, " ");
  } else {
    const found = SHIFTS.find(([, said]) => said.test(t));
    if (!found) return null;
    const meters = amount(t, "公尺|米|m(?!m)");
    const cm = amount(t, "公分|cm");
    adjust = { shift: found[0], by: cm !== undefined ? cm / 100 : (meters ?? (/點/.test(t) ? 0.1 : 0.2)) };
    rest = t.replace(found[1], " ");
  }
  const { things, phrase } = readClause(rest, lex, ctx.items, false);
  if (phrase) {
    if (!("turn" in adjust)) return null; // 往左移到床旁邊 is a place
    return facing();
  }
  const named = things.filter((m) => m.itemIds.length);
  const ids = meantObjects(t, things, ctx);
  if (!ids.length) {
    // 把狗放到地上 without a dog yet is about placing one.
    if ("shift" in adjust && named.length && /放|擺/.test(t)) return null;
    if (things.length && !ctx.room) return { type: "need-room" };
    return { type: "say", text: notPlaced(things, "調整", ctx), pending: null };
  }
  if (ids.length === 1 || EVERYTHING.test(t)) return { type: "adjust", objectIds: ids, adjust };
  const choices: Choice[] = objectLabels(ctx, ids).slice(0, 6).map(({ id, label }) => ({ label, fill: { adjust, objectIds: [id] } }));
  return { type: "say", text: "要調整哪一個？", choices, pending: { ask: "object", tasks: [], choices } };
}

const DIRECTIONS = { up: "升高", down: "降低", left: "往左移", right: "往右移", forward: "往前（離你遠一點）移", back: "往後（離你近一點）移" };

export function adjustText(name: string, adjust: Adjust): string {
  if ("turn" in adjust) return `${name}向${adjust.turn < 0 ? "右" : "左"}轉了 ${Math.abs(adjust.turn)} 度。`;
  if ("away" in adjust) return `${name}離${adjust.from}遠了 ${Math.round(adjust.by * 100)} 公分。`;
  if (adjust.shift === "floor") return `${name}放回地上了。`;
  return `${name}${DIRECTIONS[adjust.shift]}了 ${Math.round(adjust.by * 100)} 公分。`;
}

function decideMove(t: string, things: ItemMention[], phrase: Phrase | undefined, ctx: Context): Outcome {
  const ids = meantObjects(t, things, ctx);
  if (ids.length) return advance([{ intent: "move", itemIds: [], objectIds: ids, phrase }], ctx);
  if (!ctx.room) return { type: "need-room" };
  const itemIds = things[0]?.itemIds ?? [];
  const scanned = ctx.room.objects.some((o) => things[0]?.categories.includes(o.category));
  if (!itemIds.length || scanned) return { type: "say", text: notPlaced(things, "移動", ctx), pending: null };
  const name = things[0].word;
  const choices: Choice[] = [{ label: `放一個${name}進來`, fill: { tasks: [{ intent: "place", itemIds, phrase }] } }];
  return { type: "say", text: `房間裡還沒有${name}，要放一個進來嗎？`, choices, pending: { ask: "object", tasks: [], choices } };
}

function itemChoices(ctx: Context, phrase?: Phrase): Choice[] {
  return ctx.items.slice(0, 12).map((it) => ({
    label: it.name, fill: { tasks: [{ intent: "place", itemIds: [it.id], phrase }] },
  }));
}

function listItems(ctx: Context, phrase: Phrase | undefined, t: string): Outcome {
  const place = phrase && phrase.kind !== "any" && !LIST_ROOM.test(t) ? phrase : undefined;
  const at = place ? place.text + (place.relation && place.relation !== "within" ? RELATION_NAMES[place.relation] : "") : "";
  const more = ctx.items.length > 12 ? `等 ${ctx.items.length} 種` : "";
  const names = list(ctx.items.slice(0, 12).map((it) => it.name));
  const choices = itemChoices(ctx, place);
  return {
    type: "say",
    text: at ? `想在${at}放什麼？點一個：` : `可以放${names}${more}。點一個，或用照片在 Furniture 分頁產生新的：`,
    choices,
    pending: { ask: "item", tasks: [], choices },
  };
}

function listRoom(ctx: Context): Outcome {
  const count = new Map<string, number>();
  for (const o of ctx.room!.objects) count.set(categoryName(o.category), (count.get(categoryName(o.category)) ?? 0) + 1);
  const scanned = [...count].map(([name, n]) => (n > 1 ? `${name}（${n} 個）` : name));
  const mine = objectLabels(ctx, ctx.placed.map((p) => p.objectId)).map((l) => l.label);
  return {
    type: "say",
    text: `${scanned.length ? `掃描到的有${list(scanned)}。` : "掃描裡沒有認出家具。"}${mine.length ? `你放進來的有${list(mine)}。` : "你還沒有放進任何家具。"}`,
    choices: [EXAMPLES[0]],
    pending: null,
  };
}

/** Talk the rules have no answer for, with a way back to the open question, if any. */
function chat(pending: Pending | null, ctx: Context, things: ItemMention[] = []): Outcome {
  const out = unknown(ctx);
  if (pending) return { type: "chat", text: "這個我不太確定。先從這些選一個？", choices: pending.choices, pending };
  const ids = [...new Set(things.flatMap((m) => m.itemIds))].slice(0, 3);
  return ids.length ? { ...out, choices: ids.map((id) => putChoice(itemName(ctx, id))) } : out;
}

const putChoice = (name: string): Choice => ({ label: `放${name}`, fill: { say: `我想放${name}` } });

/** The furniture a free reply talks about, to tap. */
export function offers(text: string, ctx: Context): Choice[] {
  return ctx.items.filter((it) => text.includes(it.name)).slice(0, 3).map((it) => putChoice(it.name));
}

/** Claims to have done something, which talk never does. */
export const CLAIMS = /(?:已經?|幫你|我把).{0,12}(?:放|移|搬|刪|擺)(?:好|到|在|進|掉|了)|(?:放|移|搬|擺|刪|換)(?:好|掉)(?:了|囉)|換成.{1,8}(?:了|囉)/;

function unknown(ctx: Context): Extract<Outcome, { type: "chat" }> {
  const name = ctx.items.some((it) => it.name === "狗") ? "狗" : (ctx.items[0]?.name ?? "狗");
  return {
    type: "chat",
    text: `這句我沒聽懂。你可以說「把${name}放到床旁邊」、「把${name}移到書桌旁邊」或「把${name}刪掉」。`,
    choices: EXAMPLES,
    pending: null,
  };
}

/** Sentences the rules know as a whole. */
const SURE = new RegExp([HELLO, THANKS, CANCEL, RESTART, AGAIN, REGRET, WRONG, IN_THE_WAY, LIST_ITEMS, LIST_ROOM, SIZE, FITS, TURN, UNDO, FACING, WHERE]
  .map((r) => `(?:${r.source})`).join("|"));
