# Frontend Changes: Dark/Light Theme Toggle

Users can now switch between dark and light themes with an icon button fixed in the top-right corner. Dark is still the default look.

## Files changed

### `frontend/index.html`
- `<html>` now has a `data-theme` attribute (`"dark"` or `"light"`). All theme switching hangs off this attribute.
- A small inline script in `<head>` runs before first paint. It applies the saved theme from `localStorage`, or the OS preference (`prefers-color-scheme`) if nothing is saved, so the page never flashes the wrong theme.
- New `<button id="themeToggle" class="theme-toggle">` at the top of `<body>`. It holds a sun and a moon SVG icon, both `aria-hidden`. Its `aria-label`/`title` says what clicking will do ("Switch to light theme" / "Switch to dark theme").
- Cache-busting query strings bumped from `v=11` to `v=12` for `style.css` and `script.js`.

### `frontend/style.css`
- **Theme variables:** the existing dark palette now applies to `:root` and `:root[data-theme="dark"]`. A new `:root[data-theme="light"]` block overrides every variable with light colors:
  - Backgrounds `#f8fafc` / surfaces `#ffffff` / hover `#f1f5f9`
  - Text `#0f172a` (primary) and `#475569` (secondary). Both pass WCAG AA contrast on the light backgrounds.
  - Primary blue `#2563eb` (hover `#1d4ed8`), which passes AA as text on white
  - Borders `#e2e8f0`, softer shadows, and a light gray assistant bubble (`#eef2f7`) so messages stand out from the page
  - `color-scheme` is set for each theme, so native scrollbars and form controls match.
- **Hard-coded colors moved into variables** so both themes cover every element: source chips (bg, border, text, hover, focus), inline code/pre background, welcome-message shadow, send-button hover shadow, error and success message text, and the assistant bubble (`--assistant-bubble`).
- **Smooth switching:** the `html.theme-transition` class crossfades background, text, border, shadow and fill colors over 0.3s. JS adds it only while switching, so the existing hover and focus transitions keep their own timing.
- **Toggle button (`.theme-toggle`):** a 42px round button fixed top-right that uses the surface, border and shadow variables to match the sidebar styling. On hover it turns the primary color and lifts slightly, the same as the send button. It shows a `:focus-visible` focus ring using `--focus-ring`. The sun and moon icons swap with a rotate, scale and fade animation (sun in dark mode, moon in light mode).
- `prefers-reduced-motion: reduce` turns off the toggle and theme-crossfade animations.
- Mobile (≤768px): the toggle sits a bit closer to the corner, and `.chat-messages` gets extra top padding so the first message isn't hidden under the button.
- Small fix: the markdown blockquote border used an undefined `var(--primary)`. It now uses `var(--primary-color)`.

### `frontend/script.js`
- New `setupThemeToggle()`, called on `DOMContentLoaded`. Clicking the button switches `data-theme` between `dark` and `light`, saves the choice to `localStorage` (`theme` key, wrapped in try/catch for when storage isn't available) and updates the button's `aria-label`/`title`.
- `applyTheme(theme, animate)` adds `theme-transition` to `<html>` for about 350ms during the switch so the color change animates smoothly.
- Keyboard use comes from the native `<button>`: Tab focuses it, and Enter or Space toggles it.
