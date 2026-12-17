import { expect, test, type FrameLocator, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const SCREENSHOT_DIR =
  "C:/Users/hp/.gemini/antigravity/brain/2f036890-4590-47bc-8f5e-b0fd8819466e/scratch/screenshots";

test.beforeAll(() => {
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
});

test("floating panel stays compact, handles keyboard input, and opens fullscreen on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("http://127.0.0.1:5055/");
  const host = page.locator("#cg-disaster-chatbot-host");
  const launcher = host.locator("button.cg-launcher");
  await expect(page.locator("body > :not(#cg-disaster-chatbot-host)")).toHaveCount(0);
  await expect(page.getByText("Destroy Widget")).toHaveCount(0);
  await expect(page.locator(".cg-shell")).toHaveCount(0);
  await expect(host.locator(".cg-panel")).toHaveAttribute("aria-hidden", "true");
  await expect(launcher).toHaveAttribute("aria-expanded", "false");
  await launcher.click();
  const frame = widgetFrame(page);
  await expect(frame.getByRole("heading", { name: "CG Disaster Sahayak" })).toBeVisible();
  const panel = host.locator(".cg-panel");
  await expect.poll(async () => Math.round((await panel.boundingBox())?.width ?? 0)).toBe(440);
  expect(Math.round((await panel.boundingBox())?.height ?? 0)).toBe(650);
  await expect(host.locator("iframe")).not.toHaveAttribute("allow", /microphone/);
  const history = frame.getByRole("button", { name: "Conversation history" });
  await history.click();
  const drawer = frame.getByRole("dialog");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("button", { name: "Close" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  await expect(history).toBeFocused();
  const composer = frame.locator(".cg-composer-input");
  await composer.focus();
  await expect(composer).toHaveCSS("outline-style", "none");
  await composer.fill("First line");
  await composer.press("Shift+Enter");
  await page.keyboard.type("Second line");
  await expect(composer).toHaveValue("First line\nSecond line");
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(async () => Math.round((await panel.boundingBox())?.width ?? 0)).toBe(390);
  await expect.poll(async () => Math.round((await panel.boundingBox())?.height ?? 0)).toBe(844);
  await composer.press("Escape");
  await expect(panel).toHaveAttribute("aria-hidden", "true");
  await expect(launcher).toBeFocused();
});

function widgetFrame(page: Page): FrameLocator {
  return page.frameLocator("#cg-disaster-chatbot-host >> iframe.cg-iframe");
}

test("medical help displays phone links and a localized follow-up inside the reply", async ({ page }) => {
  await page.goto("http://127.0.0.1:5055/");
  await page.locator("#cg-disaster-chatbot-host >> button.cg-launcher").click();
  const frame = widgetFrame(page);
  const composer = frame.locator(".cg-composer-input");
  await composer.fill("Mujhe medical help chahiye");
  await composer.press("Enter");
  await expect(frame.getByRole("link", { name: "108", exact: true })).toHaveAttribute("href", "tel:108");
  await expect(frame.getByRole("link", { name: "112", exact: true })).toHaveAttribute("href", "tel:112");
  await expect(frame.getByText(/Kya hua aur aap kahan hain/)).toBeVisible();
  await expect(frame.getByRole("link", { name: "101", exact: true })).toHaveCount(0);
});

test("authorized host can brand the welcome and choose its suggested questions", async ({ page }) => {
  await page.goto("http://127.0.0.1:5055/widget/demo");
  await expect(page.locator("#cg-disaster-chatbot-host >> button.cg-launcher")).toBeVisible();
  await page.evaluate(() => {
    const host = window as unknown as { DisasterChatbot: {
      destroy: () => void;
      init: (options: object) => void;
    } };
    host.DisasterChatbot.destroy();
    host.DisasterChatbot.init({
      title: "Department help",
      welcomeMessage: "Ask about approved public guidance.",
      suggestions: ["Where can I find flood preparedness guidance?"],
      features: [],
    });
  });
  await expect(page.locator("#cg-disaster-chatbot-host >> .cg-panel")).toHaveAttribute("aria-hidden", "true");
  await page.locator("#cg-disaster-chatbot-host >> button.cg-launcher").click();
  const frame = widgetFrame(page);
  await expect(frame.getByRole("heading", { name: "Department help" })).toBeVisible();
  await expect(frame.getByText("Ask about approved public guidance.")).toBeVisible();
  await expect(frame.getByRole("button", { name: "Where can I find flood preparedness guidance?" })).toBeVisible();
  await expect(frame.getByRole("button", { name: "Conversation history" })).toHaveCount(0);
});

test("embedded interface: multilingual, markdown table, citations, feedback, and error handling", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (err) => errors.push(err.message));

  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("http://127.0.0.1:5055/widget/demo");
  await page.locator("#cg-disaster-chatbot-host >> button.cg-launcher").click();
  const frame = widgetFrame(page);

  await expect(frame.getByRole("heading", { name: "CG Disaster Sahayak" })).toBeVisible();
  await expect(frame.getByRole("status", { name: "Service available" })).toBeVisible();

  // Welcome categories wrapped without horizontal overflow
  const hasOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  );
  expect(hasOverflow).toBe(false);

  // Select Flood category -> shows flood suggestions
  await frame.getByRole("button", { name: "Flood", exact: true }).click();
  await expect(
    frame.getByRole("button", { name: "What do the approved flood preparedness documents say?" })
  ).toBeVisible();

  // Ask a question producing a Markdown table + citations
  const textarea = frame.locator("textarea.cg-composer-input");
  await textarea.fill("Show district shelter readiness table");
  await textarea.press("Enter");

  await expect(frame.locator(".cg-table-wrap table")).toBeVisible();
  await expect(frame.getByRole("button", { name: /Sources \(1\)/i })).toBeVisible();

  // Expand collapsed citations and verify View Source link
  await frame.getByRole("button", { name: /Sources \(1\)/i }).click();
  await frame.getByRole("button", { name: /CG Flood Preparedness/i }).click();
  const sourceLink = frame.getByRole("link", { name: "View source" });
  await expect(sourceLink).toHaveAttribute("href", /\/sources\/.+/);

  // Copy & Helpful feedback
  await frame.getByRole("button", { name: "Helpful", exact: true }).click();
  await expect(frame.getByText("Feedback recorded")).toBeVisible();

  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, "widget-conversation-1366x768.png"),
  });

  // Language switch to Hindi preserves existing conversation & localizes UI
  await frame.locator("select.cg-lang-select").selectOption("hi");
  await expect(frame.getByText("स्रोत (1)")).toBeVisible();
  await expect(frame.locator(".cg-table-wrap table")).toBeVisible();

  // Language switch to Hinglish
  await frame.locator("select.cg-lang-select").selectOption("hinglish");
  await expect(frame.getByText("Srot (Sources) (1)")).toBeVisible();

  // New conversation resets to localized welcome screen
  await frame.getByRole("button", { name: "Nayi baat-cheet" }).click();
  await expect(frame.getByRole("heading", { name: "Aaj main aapki kya madad kar sakta hoon?" })).toBeVisible();

  expect(errors).toEqual([]);
});

test("portal demo: Shadow DOM isolation, minimize persistence, maximize, keyboard, and destroy/reinit", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("http://127.0.0.1:5055/widget/demo");

  // Launcher exists, panel is closed initially (does not auto-open)
  const launcher = page.locator("#cg-disaster-chatbot-host >> button.cg-launcher");
  const panel = page.locator("#cg-disaster-chatbot-host >> section.cg-panel");
  await expect(launcher).toBeVisible();
  await expect(panel).toHaveAttribute("aria-hidden", "true");

  // Verify Shadow DOM style isolation: host global orange button CSS did NOT leak into launcher
  const launcherBg = await launcher.evaluate((el) => getComputedStyle(el).backgroundColor);
  expect(launcherBg).toBe("rgb(17, 74, 155)"); // #114A9B

  const hostBtnBg = await page.locator("#demo-open-btn").evaluate((el) => getComputedStyle(el).backgroundColor);
  expect(hostBtnBg).toBe("rgb(234, 88, 12)"); // #EA580C host orange preserved

  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, "portal-demo-closed-1366x768.png"),
  });

  // Open via keyboard focus + Enter
  await launcher.focus();
  await page.keyboard.press("Enter");
  await expect(panel).toHaveAttribute("aria-hidden", "false");

  const frame = widgetFrame(page);
  await expect(frame.getByRole("heading", { name: "CG Disaster Sahayak" })).toBeVisible();

  // Send a query inside widget
  await frame.getByRole("button", { name: "What do the approved flood preparedness documents say?" }).click();
  await expect(frame.locator(".cg-markdown")).toContainText("elevated shelters");

  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, "portal-demo-open-1366x768.png"),
  });

  // Maximize & restore
  await frame.getByRole("button", { name: "Expand window" }).click();
  await expect(panel).toHaveClass(/cg-panel--maximized/);
  await frame.getByRole("button", { name: "Restore window" }).click();
  await expect(panel).not.toHaveClass(/cg-panel--maximized/);

  // Minimize and re-open -> conversation is preserved!
  await frame.getByRole("button", { name: "Minimize" }).click();
  await expect(panel).toHaveAttribute("aria-hidden", "true");
  await launcher.click();
  await expect(panel).toHaveAttribute("aria-hidden", "false");
  await expect(frame.locator(".cg-markdown")).toContainText("elevated shelters");

  // Destroy & Reinitialize with green theme and bottom-left position
  await page.locator("#demo-destroy-btn").click();
  await expect(page.locator("#cg-disaster-chatbot-host")).toHaveCount(0);

  await page.locator("#cfg-theme").selectOption("#0F5132");
  await page.locator("#cfg-position").selectOption("bottom-left");
  await page.locator("#demo-reinit-btn").click();
  await expect(page.locator("#cg-disaster-chatbot-host")).toHaveCount(1);
  const greenLauncherBg = await page
    .locator("#cg-disaster-chatbot-host >> button.cg-launcher")
    .evaluate((el) => getComputedStyle(el).backgroundColor);
  expect(greenLauncherBg).toBe("rgb(15, 81, 50)"); // #0F5132
});

test("cross-origin portal embedding (port 4173 -> 5055) works securely", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("http://127.0.0.1:4173/");

  const launcher = page.locator("#cg-disaster-chatbot-host >> button.cg-launcher");
  await expect(launcher).toBeVisible();
  await launcher.click();

  const frame = widgetFrame(page);
  await expect(frame.getByRole("heading", { name: "CG Disaster Sahayak" })).toBeVisible();

  // Test Hindi UI switch inside cross-origin iframe
  await frame.getByLabel("Language").selectOption("hi");
  await expect(frame.getByRole("heading", { name: "आज मैं आपकी क्या सहायता कर सकता हूँ?" })).toBeVisible();

  await frame.locator("textarea.cg-composer-input").fill("बाढ़ से बचाव के लिए क्या करें?");
  await frame.locator("textarea.cg-composer-input").press("Enter");
  await expect(frame.locator(".cg-markdown")).toContainText("स्वीकृत एसओपी");
});

test("security: unauthorized origin is blocked from framing /widget/chat", async ({ page }) => {
  const response = await page.goto("http://127.0.0.1:5055/widget/chat?parent=https://evil.example");
  expect(response?.status()).toBe(403);
});

test("admin dashboard: authentication, health stats, incoming scan, and reviewer test console", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("http://127.0.0.1:5055/admin");

  await expect(page.getByRole("heading", { name: "Centralized Knowledge Base Administration" })).toBeVisible();
  await page.locator("#token").fill("test-admin-token-with-at-least-32-chars");
  await page.getByRole("button", { name: "Load Knowledge Base" }).click();

  await expect(page.getByRole("heading", { name: "CG Flood Preparedness & Response SOP" })).toBeVisible();
  await expect(page.getByText("Indexed Passages")).toBeVisible();

  await page.getByRole("button", { name: "Scan Incoming Directory" }).click();
  await expect(page.locator("#status")).toContainText("Incoming scan:");

  await page.locator("#reviewer-test textarea[name='question']").fill("Flood preparedness?");
  await page.getByRole("button", { name: "Run Reviewer Query" }).click();
  await expect(page.locator("#test-output")).toContainText("elevated shelters");

  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, "admin-dashboard-1366x768.png"),
  });
});

for (const vp of [
  { name: "mobile-320", width: 320, height: 568 },
  { name: "mobile-390", width: 390, height: 844 },
  { name: "tablet-768", width: 768, height: 1024 },
  { name: "desktop-1920", width: 1920, height: 1080 },
]) {
  test(`responsive layout & zero overflow at ${vp.width}x${vp.height}`, async ({ page }) => {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await page.goto("http://127.0.0.1:5055/widget/demo");

    const launcher = page.locator("#cg-disaster-chatbot-host >> button.cg-launcher");
    await launcher.click();

    const panel = page.locator("#cg-disaster-chatbot-host >> section.cg-panel");
    await expect(panel).toHaveAttribute("aria-hidden", "false");

    const box = await panel.boundingBox();
    expect(box).not.toBeNull();
    if (box) {
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.y).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(vp.width + 1);
      expect(box.y + box.height).toBeLessThanOrEqual(vp.height + 1);
    }

    const frame = widgetFrame(page);
    await expect(frame.locator("textarea.cg-composer-input")).toBeVisible();

    const frameOverflow = await frame.locator("body").evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth
    );
    expect(frameOverflow).toBe(false);

    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, `viewport-${vp.name}.png`),
    });
  });
}
