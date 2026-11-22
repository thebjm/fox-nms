import { vi, describe, it, expect } from "vitest";

describe("minimal setInterval spy test", () => {
  it("checks mock.results[0].value", () => {
    const setIntervalSpy = vi.spyOn(globalThis, "setInterval");
    let timerId: ReturnType<typeof setInterval> | undefined;

    try {
      timerId = globalThis.setInterval(Math.random, 1000);

      expect(setIntervalSpy).toHaveBeenCalledTimes(1);
      expect(setIntervalSpy).toHaveBeenCalledWith(Math.random, 1000);

      const mr = setIntervalSpy.mock.results[0];

      if (!mr || mr.type !== "return") {
        throw new Error("Expected setInterval spy to return a timer ID");
      }

      expect(mr.value).toBe(timerId);

      console.log("Direct call result:", timerId);
      console.log("Mock result:", mr);
      console.log("Timer ID:", mr.value);
    } finally {
      if (timerId !== undefined) {
        globalThis.clearInterval(timerId);
      }

      vi.restoreAllMocks();
    }
  });
});