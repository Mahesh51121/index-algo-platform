import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ConfirmDialog } from "./ConfirmDialog";

describe("ConfirmDialog", () => {
  it("enables the action only when the exact phrase is typed", async () => {
    const onConfirm = vi.fn();
    render(<ConfirmDialog open title="Reset" body="Stops every session." phrase="RESET PAPER" action="Reset" onConfirm={onConfirm} onClose={() => {}} />);
    const button = screen.getByRole("button", { name: "Reset" });
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Confirmation phrase"), "reset paper");
    expect(button).toBeDisabled();
    await userEvent.clear(screen.getByLabelText("Confirmation phrase"));
    await userEvent.type(screen.getByLabelText("Confirmation phrase"), "RESET PAPER");
    expect(button).toBeEnabled();
    await userEvent.click(button);
    expect(onConfirm).toHaveBeenCalledWith("RESET PAPER");
  });

  it("shows a server error", () => {
    render(<ConfirmDialog open title="t" body="b" phrase="X" action="Go" onConfirm={() => {}} onClose={() => {}} error="Kite is not configured" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Kite is not configured");
  });
});
