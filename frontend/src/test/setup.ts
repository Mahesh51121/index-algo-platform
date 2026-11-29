import "@testing-library/jest-dom/vitest";
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";
afterEach(() => cleanup());

// jsdom does not implement modal dialogs; a minimal stand-in keeps the open attribute in sync.
const proto = HTMLDialogElement.prototype as HTMLDialogElement & { showModal: () => void; close: () => void };
proto.showModal = function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
proto.close = function (this: HTMLDialogElement) {
  if (!this.hasAttribute("open")) return;
  this.removeAttribute("open");
  this.dispatchEvent(new Event("close"));
};
