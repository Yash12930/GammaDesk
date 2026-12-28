// Searching as it is typed. The list shown is always the last text's: an older answer that comes later is dropped, and
// Enter waits for the list of what is typed.
import { toast } from "./fmt.js";

// ask(text): what matches; show(hits); clear(): nothing is typed; failed(error)
export function typing(input, ask, show, clear, failed = (e) => toast(e.message, "err")) {
  let timer = null, seq = 0, late = false;  // late: what is typed has no list yet
  const stop = () => { clearTimeout(timer); seq++; late = false; };
  // the list now; true once it is shown (not: something else was typed meanwhile, or it was closed)
  const run = async () => {
    stop();
    const text = input.value.trim(), mine = seq;
    if (!text) { clear(); return false; }
    late = true;
    try {
      const hits = await ask(text);
      if (mine !== seq) return false;
      late = false; show(hits);
      return true;
    } catch (e) {
      if (mine === seq) { late = false; failed(e); }
      return false;
    }
  };
  input.addEventListener("input", () => { stop(); late = true; timer = setTimeout(run, 150); });
  return { run, stop, ready: async () => !late || run() };
}
