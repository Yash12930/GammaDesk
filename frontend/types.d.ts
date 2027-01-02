// The shapes the page works with, for the type check only (see README, Tests). The page doesn't load this file.

// ---- the page
declare const LightweightCharts: any;  // from its <script> tag

// Elements are looked up by id or class, and what kind they are is in index.html: not checked
interface Document { getElementById(id: string): any }
interface ParentNode { querySelector(selectors: string): any; querySelectorAll(selectors: string): NodeListOf<any> }
interface Window { webkitAudioContext: typeof AudioContext }
interface CSSStyleDeclaration { zoom: string }

// ---- what the server sends
type Side = "BUY" | "SELL";
type OrderType = "MARKET" | "LIMIT" | "SL" | "SL-M";
type Kind = "CE" | "PE" | "FUT" | "EQ" | "IDX";
type OrderRef = string | string[] | null;  // an order's id, or its slices'

interface Inst {
  token: number; symbol: string; exchange: string; name: string; kind: Kind; expiry: string | null; strike: number | null;
  lot_size: number; tick_size: number; multiplier: number; key: string; tradable: boolean;
}
interface AtmInst extends Inst { atm_strike: number; max_qty?: number | null }

interface Contracts { name: string; spot: Inst | null; futures: Inst[]; expiries: string[]; strikes?: [number, number | null, number | null][] }

interface Tick {
  token: number; ltp: number; ts?: number; close?: number; change?: number; change_pct?: number; open?: number; high?: number; low?: number;
  volume?: number; oi?: number; bid?: number; ask?: number;
}

interface Position {
  symbol: string; exchange: string; token: number; product: string; qty: number; avg_price: number; realised: number; multiplier: number;
  // null: no price. over (paper): the expiry day of its contract is over (token is 0 then); settled: the price it was closed at
  ltp: number | null; pnl: number | null; expiry?: string | null; over?: boolean; settled?: number | null;
}

// an ATM leg; with op and price, an LTP leg
interface Atm { name: string; kind: Kind; steps: number; expiry: string; op?: string; price?: number }

type LegStatus = "pending" | "entering" | "open" | "exiting" | "closed" | "left" | "error" | "unsent";
type AlgoState = "draft" | "waiting" | "entering" | "running" | "exiting" | "stopped" | "done";
type Then = "enter" | "exit" | "orders" | "basket" | "alert";

interface AlgoLeg {
  token: number; symbol: string; exchange: string; kind: Kind; lot_size: number; multiplier: number; side: Side; lots: number; order_type: OrderType;
  price: number; trigger_price: number; qty: number; entry_price: number | null; exit_price: number | null; status: LegStatus;
  entry_order: OrderRef; exit_order: OrderRef; exit_tries: number; note: string; held: boolean; atm: Atm | null; atm_strike: number | null;
  // from Start on
  adjust?: number; adjust_order?: OrderRef; adjusting?: boolean; adjusted?: boolean; adjust_failed?: boolean; booked?: number; adopted?: boolean;
  product?: string; unsent?: boolean; exit_wait?: boolean; part_sent?: boolean; final_pnl?: number;
  best?: number;  // its best price since entry
  exit_qty?: number; exit_short?: boolean; exit_at?: number; exit_again?: boolean;
  ltp: number | null; pnl: number | null; name: string | null; strike: number | null; expiry: string | null; max_qty: number | null; tick_size: number | null;
}

interface RuleOrder {
  leg: number | null; token: number; symbol: string; exchange?: string; lot_size?: number; tick_size?: number | null; side: Side | "CLOSE"; qty: number | string;
  order_type?: OrderType; price?: number; trigger_price?: number;
}

// what is set in a rule, and what the server adds to it
interface FormRule { name: string; when: string; then: Then; times: number | string; stop: boolean; basket: string; actions: RuleOrder[] }
interface AlgoRule extends FormRule { times: number; fired: number; armed: boolean; now: string | number | boolean | null; error: string | null }

// what a list's rules wait for; met: it has been TRUE since Start. when "": none
interface AlgoTrigger { when: string; met: boolean; now: boolean | null; error: string | null }
type RuleKey = "rules" | "entry_rules";

interface LogLine { time: string; msg: string; level: string; notify?: string }

interface Algo {
  id: string; state: AlgoState; created: number; started: number | null; ended: number | null; name: string; description: string; phone: boolean;
  mode: "enter" | "watch"; product: string; legs: AlgoLeg[]; rules: AlgoRule[]; entry_rules: AlgoRule[]; entry_join: "or" | "and"; exit_join: "or" | "and";
  entry_trigger: AlgoTrigger; exit_trigger: AlgoTrigger;
  log: LogLine[]; orders: object[]; pnl: number | null; peak: number | null; low: number | null; realised: number; exit_reason: string | null;
  sending?: string; seq: number;
  marks?: Record<string, { token: number | null; start: number; high: number; low: number; now: number }>;  // first, highest and lowest value of what a rule trails; token: null for a formula
}

interface FnParam { name: string; kind: string; choices: string[]; optional: boolean; default: string; repeats: boolean }
interface Fn { name: string; sig: string; desc: string; cat: string; params: FnParam[] }

// ---- the editor of js/algos/
// a leg being edited. lots: as typed. srv: its place in the saved algo; qtyBad: a quantity that isn't whole lots; err: why it has no contract
interface FormLeg {
  token: number; symbol: string; side: Side; lots: number | string; lot_size: number; held?: boolean; order_type?: OrderType; price?: number; trigger_price?: number;
  kind?: Kind; exchange?: string; name?: string; expiry?: string; strike?: number; multiplier?: number; tick_size?: number | null; max_qty?: number | null;
  atm?: Atm | null; atm_strike?: number | null; leg?: number | null; srv?: number; qtyBad?: string | null; err?: string;
}

interface Form {
  id: string | null; name: string; description: string; phone: boolean; mode: "enter" | "watch"; product: string; legs: FormLeg[]; rules: FormRule[]; entry_rules: FormRule[];
  entry_join: "or" | "and"; exit_join: "or" | "and"; entry_trigger: { when: string } | null; exit_trigger: { when: string } | null;
}

// a tab's state. pos*: open positions by token (posRows: every product's row), when they were read (posAt) and whether that worked (posOk)
interface PanelState {
  list: Algo[]; seq: number; sel: string | null; form: Form | null; dirty: boolean; picker: "positions" | "basket" | null; busy: boolean; descOpen?: boolean;
  fns?: Fn[]; fnCat?: string; atmAt?: number;
  posAvg?: Map<number, number>; posQty?: Map<number, number>; posRow?: Map<number, Position>; posRows?: Map<number, Position[]>;
  posAt?: number; posSeq?: number; posDone?: number; posOk?: boolean;
}

// what the parts of a tab share: its state, its words, and each part's functions
interface PanelBase { A: PanelState; $: (id: string) => any; P: "al" | "at"; isAlerts: boolean; MODE: "enter" | "watch"; noun: string; Noun: string; tab: string }

interface ListPart {
  mine(list: Algo[]): Algo[]; stateText(a: Algo): string; current(): Algo | undefined; renderEmpty(): void; renderList(): void; select(id: string): void;
  upsert(a: Algo): void; reloadAlgos(): Promise<void>;
}
interface FormPart {
  newAlgo(): void; add(inst: Inst, leg?: { side?: Side; qty?: number; held?: boolean; avg_price?: number }): void; pushLeg(f: Form, l: FormLeg): void;
  atLtp(f: Form, l: FormLeg, inst: { token: number; tick_size?: number | null }): void; touch(): void; legProblem(l: FormLeg, mode: string): string; formProblems(f: Form): string[];
  checkForm(what: string): boolean; guarded<T>(fn: () => T | Promise<T>): Promise<T | undefined>; payload(): any; save(quiet?: boolean): Promise<boolean>;
  testBody(expr: string): object;
}
interface ActionsPart { startAlgo(): Promise<void>; action(kind: string): Promise<void>; squareOff(a: Algo): Promise<void> }
interface DetailPart { renderDetail(): void }
interface LegsPart { secLegs(f: Form, a: Algo | undefined): HTMLElement; typeCell(l: FormLeg | RuleOrder): HTMLElement }
interface InstrumentPart {
  serverLeg(l: FormLeg, a: Algo | null | undefined): AlgoLeg | null; setAtm(f: Form, l: FormLeg, atm: Atm): Promise<void>; followAtm(a: Algo | null): void;
  whatCell(f: Form, l: FormLeg): HTMLElement;
}
interface FormulaBoxPart {
  numIn(obj: object, key: string, attrs?: object): HTMLElement; textIn(obj: object, key: string, attrs?: object): HTMLElement;
  exprBox(obj: object, key: string, legs?: FormLeg[]): HTMLElement;
}
interface RulesPart { secRules(f: Form, key: RuleKey): HTMLElement; ruleStateText(r: AlgoRule, a: Algo): string; triggerStateText(a: Algo, key: RuleKey): string }
interface LivePart { patchLive(): void; loadPositionAverages(force?: boolean): Promise<boolean>; paintDraftLegs(): void }

type Ui = PanelBase & ListPart & FormPart & ActionsPart & DetailPart & LegsPart & InstrumentPart & FormulaBoxPart & RulesPart & LivePart;
