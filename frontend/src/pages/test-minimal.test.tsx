import { render } from "@testing-library/react";
import { test } from "vitest";
import DeviceDetails from "./DeviceDetails";

test("minimal test", () => {
  render(<DeviceDetails selectedDeviceId="dev-001" setSelectedDeviceId={() => {}} />);
});
