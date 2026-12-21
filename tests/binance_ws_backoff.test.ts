import assert from "node:assert/strict";
import test from "node:test";
import { calculateFullJitterDelay } from "../BinanceFuturesEngineCatE.js";

test("full jitter spans zero through the exponential ceiling", () => {
  assert.equal(calculateFullJitterDelay(1, () => 0), 0);
  assert.equal(calculateFullJitterDelay(1, () => 0.5), 500);
  assert.equal(calculateFullJitterDelay(1, () => 0.999), 999);
});

test("full jitter exponential ceiling is capped at 30 seconds", () => {
  assert.equal(calculateFullJitterDelay(1, () => 0.999), 999);
  assert.equal(calculateFullJitterDelay(6, () => 0.999999999), 30000);
  assert.equal(calculateFullJitterDelay(100, () => 0.999999999), 30000);
});

test("invalid attempts and random samples fail explicitly", () => {
  assert.throws(() => calculateFullJitterDelay(0), RangeError);
  assert.throws(() => calculateFullJitterDelay(1.5), RangeError);
  assert.throws(() => calculateFullJitterDelay(1, () => -0.1), RangeError);
  assert.throws(() => calculateFullJitterDelay(1, () => 1), RangeError);
});
