# Phase 8 — Manual device verification checklist

Status: **open manual checklist** (reconciled 2026-12-30). Mobile parity phases 0–4 and 6–7 are implemented in code; phase 5 is partial (responsive chart height, timeframe chips, server RSI chip and FVG overlay, and an FVG/Volume overlay bottom sheet; full-screen chart mode and more indicators remain open). See `docs/MOBILE_REDESIGN_AND_DESKTOP_PARITY_PLAN.md`. No real-device results are recorded.

Target URL: https://beacon-go4wealth.fly.dev

Use a real phone on Wi-Fi and mobile data. Sign in with a test account before
each section.

## 1. Install (PWA)

- [ ] Chrome/Edge on Android: open the URL, tap "Install Beacon", confirm the
      app opens in standalone mode.
- [ ] Safari on iOS: open the URL, tap Share, then "Add to Home Screen",
      confirm the icon and name match the manifest.
- [ ] The installed app opens full screen with no browser address bar.
- [ ] The offline page shows when the device is offline after install.
- [ ] App shortcuts (Positions, Risk) open the right pages.

## 2. Push notifications

- [ ] Open More -> push panel. The panel renders without errors.
- [ ] Tap "Enable alerts", grant permission, confirm the panel shows "on".
- [ ] Tap "Send test alert", confirm a notification arrives.
- [ ] Background the app, queue a test alert, confirm it arrives.
- [ ] Tap a notification, confirm it opens the linked page.
- [ ] Tap "Turn off alerts", confirm the panel shows "off".
- [ ] Deny permission, reopen, confirm the blocked state and "Check again".

## 3. Lighthouse (desktop Chrome)

- [ ] Run Lighthouse on `/` for Performance, Accessibility, Best Practices, SEO.
- [ ] Record scores. Target: no red (below 50) items.
- [ ] Run Lighthouse on `/ui/positions-execution` while signed in.
- [ ] Run Lighthouse on `/ui/signal-dashboard` while signed in.
- [ ] Confirm no console errors during each run.

## 4. Accessibility

- [ ] Tab through the home, signals, positions, and billing pages with a keyboard.
- [ ] Confirm focus rings are visible on every interactive control.
- [ ] Confirm the emergency halt and safety banner are reachable on mobile.
- [ ] Run a screen reader (TalkBack or VoiceOver) on the five tabs.
- [ ] Confirm every icon-only button has an accessible name.
- [ ] Check color contrast on the credit meters and badges.

## 5. Sign-off

- [ ] Date and device tested:
- [ ] Tester:
- [ ] Result: pass / fail (list failures)