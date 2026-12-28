// What can be picked for a leg or in a formula, from the server.
import { api } from "../api.js";

// what can be picked for a name (and an expiry's strikes), kept for the day
export const picks = new Map();

export function kept(url) {
  const key = `${new Date().toDateString()} ${url}`;
  if (!picks.has(key)) picks.set(key, api(url).catch((e) => { picks.delete(key); throw e; }));
  return picks.get(key);
}

export const contracts = (name, expiry = "") => kept(`/api/contracts?name=${encodeURIComponent(name)}${expiry ? `&expiry=${expiry}` : ""}`);
export const underlyings = () => kept("/api/underlyings");
export const functions = () => kept("/api/expr/functions");
