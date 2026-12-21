# MovieHub — Design System

**Last updated:** December 2026

## Philosophy

MovieHub uses a dark, cinematic aesthetic with subtle depth and clear hierarchy. Tailwind CSS (CDN) provides utility classes; `app/static/css/app.css` holds only a couple of global overrides. No component library, no build step.

## Color Palette

Defined in the Tailwind CDN config in `app/templates/base.html`:

```js
tailwind.config = {
  theme: {
    extend: {
      colors: {
        ink: "#0F1015",      // page background
        surface: "#181A22",  // cards, panels
        card: "#20232D",     // raised cards
        accent: "#E50914",   // CTAs, highlights, links
      }
    }
  }
};
```

**Usage:**
- Background: `bg-ink` on `<body>`
- Cards/panels: `bg-surface`, `bg-card`
- Text: `text-white` (primary), `text-gray-400` (secondary), `text-accent` (links)
- Badges and statuses: standard Tailwind palette (`bg-{color}-500/20 text-{color}-400`)

## Typography

**Font stack:**
```css
font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
```

**Scale:**
- Page heading: `text-3xl font-bold` (30px)
- Section heading: `text-lg font-medium` (18px)
- Body: `text-sm` (14px)
- Small: `text-xs` (12px)
- Tiny: `text-[10px]` (10px)

**Weight:**
- Bold: `font-bold` (headings)
- Medium: `font-medium` (section headers, labels)
- Semibold: `font-semibold` (buttons, key info)
- Normal: body text

## Spacing

Tailwind's default scale (4px increments):
- Micro: `gap-1` (4px), `p-2` (8px)
- Small: `gap-3` (12px), `p-4` (16px)
- Medium: `gap-4` (16px), `p-6` (24px)
- Large: `gap-6` (24px), `mt-6` (24px), `py-8` (32px)
- Section: `py-12` (48px), `mt-8` (32px)

**Consistent spacing:**
- Cards: `p-6` padding, `mt-6` margin between
- Forms: `space-y-4` or `space-y-6` between field groups
- Grid gaps: `gap-4` (cards), `gap-6` (sections)

## Components

### Buttons

**Primary (action):**
```html
<button class="rounded bg-accent/80 px-5 py-2 text-sm font-semibold hover:bg-accent">
  Save
</button>
```

**Secondary (cancel, back):**
```html
<a href="..." class="rounded-lg border border-white/10 px-4 py-2 text-sm font-semibold hover:bg-white/5">
  Back
</a>
```

**Danger (delete, reject):**
```html
<button class="rounded bg-red-600/80 px-4 py-2 text-sm font-semibold hover:bg-red-600">
  Delete
</button>
```

**Success (approve):**
```html
<button class="rounded bg-green-600 px-5 py-2 text-sm font-semibold hover:opacity-90">
  Test email
</button>
```

**Ghost (minor action):**
```html
<button class="text-sm text-gray-400 hover:text-white">Revoke</button>
```

**Disabled:**
```html
<button disabled class="rounded bg-gray-700 px-4 py-2 text-sm text-gray-500 cursor-not-allowed">
  Processing
</button>
```

### Cards

**Standard card:**
```html
<div class="rounded-lg border border-white/10 bg-card p-6">
  <h2 class="text-lg font-medium">Title</h2>
  <p class="mt-2 text-sm text-gray-400">Description</p>
</div>
```

**Stat card (dashboard):**
```html
<div class="rounded-lg border border-white/10 bg-card p-6">
  <p class="text-sm text-gray-400">Movies</p>
  <p class="mt-2 text-3xl font-bold">1,234</p>
  <p class="mt-1 text-xs text-green-400">+12 this week</p>
</div>
```

**Form card:**
```html
<div class="rounded-lg border border-white/10 bg-card p-6">
  <h2 class="text-lg font-medium">Section</h2>
  <div class="mt-4 space-y-4">
    <!-- fields -->
  </div>
</div>
```

### Form Inputs

**Text input:**
```html
<label class="block">
  <span class="text-sm text-gray-400">Label</span>
  <input type="text" name="field" value="..." 
         class="mt-1 w-full rounded bg-surface px-3 py-2 text-sm text-white ring-1 ring-white/10 focus:outline-none focus:ring-2 focus:ring-accent">
</label>
```

**Number input:**
```html
<input type="number" min="0" max="10000" 
       class="mt-1 w-full rounded bg-surface px-3 py-2 text-sm text-white ring-1 ring-white/10 focus:outline-none focus:ring-2 focus:ring-accent">
```

**Checkbox:**
```html
<label class="flex items-center gap-3 text-sm text-gray-300">
  <input type="checkbox" name="flag" class="h-4 w-4 accent-accent">
  Enable feature
</label>
```

**Radio (card-style):**
```html
<label class="flex items-start gap-3 rounded-lg border border-white/10 p-4 hover:bg-white/5">
  <input type="radio" name="mode" value="option" class="mt-1 h-4 w-4 accent-accent">
  <span>
    <span class="block font-medium">Option title</span>
    <span class="mt-0.5 block text-xs text-gray-400">Description text</span>
  </span>
</label>
```

**Textarea:**
```html
<textarea name="description" rows="4" 
          class="mt-1 w-full rounded bg-surface px-3 py-2 text-sm text-white ring-1 ring-white/10 focus:outline-none focus:ring-2 focus:ring-accent"></textarea>
```

**Select:**
```html
<select name="status" 
        class="mt-1 w-full rounded bg-surface px-3 py-2 text-sm text-white ring-1 ring-white/10 focus:outline-none focus:ring-2 focus:ring-accent">
  <option value="draft">Draft</option>
  <option value="published">Published</option>
</select>
```

### Badges

**Status badges:**
```html
<span class="rounded-full bg-green-500/20 px-3 py-1 text-xs text-green-400">Approved</span>
<span class="rounded-full bg-yellow-500/20 px-3 py-1 text-xs text-yellow-400">Pending</span>
<span class="rounded-full bg-red-500/20 px-3 py-1 text-xs text-red-400">Rejected</span>
<span class="rounded-full bg-blue-500/20 px-3 py-1 text-xs text-blue-400">Verified</span>
```

**Role badges:**
```html
<span class="rounded-full bg-accent/20 px-3 py-1 text-xs text-accent">Super Admin</span>
```

### Flash Messages

**Success:**
```html
<div class="mt-6 rounded-lg border border-green-500/20 bg-green-500/10 px-4 py-3 text-green-400">
  Settings saved.
</div>
```

**Error:**
```html
<div class="mt-6 rounded-lg border border-red-500/20 bg-red-500/10 px-4 py-3 text-red-400">
  Invalid email or password.
</div>
```

**Warning:**
```html
<div class="mt-6 rounded-lg border border-yellow-500/20 bg-yellow-500/10 px-4 py-3 text-yellow-400">
  Email verification required.
</div>
```

### Tables

```html
<div class="mt-6 overflow-hidden rounded-lg border border-white/10">
  <table class="w-full text-sm">
    <thead class="bg-surface text-left text-gray-400">
      <tr>
        <th class="px-4 py-3">Column</th>
      </tr>
    </thead>
    <tbody class="divide-y divide-white/5">
      <tr>
        <td class="px-4 py-3">Value</td>
      </tr>
    </tbody>
  </table>
</div>
```

### Sidebar (Admin)

**Nav item (inactive):**
```html
<a href="/admin-panel/path/" class="flex items-center gap-3 rounded-lg px-3 py-2 text-sm text-gray-400 hover:bg-white/5 hover:text-gray-200">
  <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-transparent"></span>
  Label
</a>
```

**Nav item (active):**
```html
<a href="/admin-panel/path/" class="flex items-center gap-3 rounded-lg px-3 py-2 text-sm bg-raise text-white">
  <span class="h-1.5 w-1.5 shrink-0 rounded-full bg-accent"></span>
  Label
</a>
```

**Group label:**
```html
<p class="px-3 pt-5 pb-1 text-xs font-medium text-gray-600">Section</p>
```

> Note: `bg-raise` is used by the dashboard and sidebar templates, but `raise` is not currently defined in the Tailwind config, so it renders as a no-op.

### Vault Links (Click-to-Reveal)

```html
<div class="rounded-lg border border-white/10 bg-card p-4">
  <button onclick="document.getElementById('vault-1').classList.toggle('hidden')" 
          class="text-sm font-semibold text-accent hover:underline">
    🔐 Reveal links
  </button>
  <div id="vault-1" class="hidden mt-3 space-y-2">
    <a href="..." target="_blank" rel="noopener noreferrer" 
       class="flex items-center justify-between rounded bg-surface px-3 py-2 text-sm hover:bg-raise">
      <span>1080p</span>
      <span class="text-xs text-gray-400">example.com</span>
    </a>
  </div>
</div>
```

### Movie/Series Posters

```html
<div class="aspect-[2/3] overflow-hidden rounded-lg bg-surface">
  <img src="..." alt="Title" class="h-full w-full object-cover">
</div>
```

## Layout

### Page container

**Standard:**
```html
<section class="mx-auto max-w-6xl">
  <!-- content -->
</section>
```

**Narrow (forms, settings):**
```html
<section class="mx-auto max-w-3xl">
  <!-- content -->
</section>
```

### Grid layouts

**Card grid (3 columns on desktop):**
```html
<div class="grid gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
  <!-- cards -->
</div>
```

**Two-column form:**
```html
<div class="grid gap-4 sm:grid-cols-2">
  <!-- fields -->
</div>
```

## Responsive Breakpoints

Tailwind defaults:
- `sm:` ≥640px (tablet portrait)
- `md:` ≥768px (tablet landscape)
- `lg:` ≥1024px (desktop)
- `xl:` ≥1280px (large desktop)

**Mobile-first:** Start with single column, add `sm:grid-cols-2`, `lg:grid-cols-4` etc.

## Animations

**Hover transitions:**
```css
transition-colors duration-150
```

**Subtle hover states:**
- Buttons: `hover:bg-accent` (background change)
- Links: `hover:text-white` (text color change)
- Cards: `hover:bg-white/5` (subtle highlight)

**No complex animations:** No fade-ins, slide-overs, or loading spinners. Keep it fast and predictable.

## Accessibility

- **Contrast:** WCAG AA compliant (4.5:1 for text, 3:1 for UI components)
- **Focus rings:** `focus:ring-2 focus:ring-accent` on all inputs/buttons
- **Semantic HTML:** `<nav>`, `<main>`, `<section>`, `<h1>`–`<h6>`
- **Alt text:** Required on all images (`alt=""` for decorative)
- **Form labels:** Every input wrapped in `<label>` with visible text
- **Keyboard navigation:** No keyboard traps, visible focus indicators

## Icons

**Emoji (preferred for quick visual cues):**
- 🔐 Secure vault
- ✓ Verified
- ⚠ Not verified
- ★ Rating
- → Arrow (link)

**No icon library:** Emoji + text labels, no Feather/Heroicons to avoid extra HTTP requests.

## Date/Time Display

**Jinja filter:**
```jinja2
{{ movie.created_at|local_dt|strftime('%b %d, %Y') }}
```

Converts naive UTC → site display timezone (`MOVIEHUB_TIMEZONE`).

**Relative times:**
```jinja2
{{ review.created_at|local_dt|strftime('%b %d') }}
```

Short format on tables, full format on detail pages.

## Empty States

```html
<p class="mt-6 text-sm text-gray-400">No pending submissions.</p>
```

Simple, one-line message. No illustrations.

## Loading States

**Button disabled while submitting:**
```html
<button type="submit" onclick="this.disabled=true; this.textContent='Saving...'; this.form.submit();" 
        class="rounded bg-accent/80 px-5 py-2 text-sm font-semibold hover:bg-accent disabled:opacity-50">
  Save settings
</button>
```

## Error Pages

**404:**
```html
<section class="mx-auto max-w-xl py-24 text-center">
  <h1 class="text-6xl font-bold text-accent">404</h1>
  <p class="mt-4 text-lg text-gray-400">Page not found</p>
  <a href="/" class="mt-8 inline-block rounded bg-accent/80 px-6 py-3 text-sm font-semibold hover:bg-accent">
    Back to home
  </a>
</section>
```

**429:** `app/templates/errors/429.html` follows the same shape, with `{{ message }}` supplied by the rate limiter (a generic "too many requests" line, or the endpoint's own `error_message`) — the message ends with the concrete wait, e.g. "Try again in 53 seconds.", so a blocked visitor knows when to retry.

## CSS Architecture

**`app/static/css/app.css` (9 lines):**
- Smooth scrolling on `html`
- Hides the native `<details>` disclosure marker on the mobile menu
- No component classes; everything else is Tailwind utilities

**Tailwind CDN config in `app/templates/base.html`:** see Color Palette above.

**Production:** Compile Tailwind via the standalone CLI (no Node), vendor HTMX with an SRI hash, inline critical CSS.

## Component Inventory

| Component | Template | Purpose |
|-----------|----------|---------|
| Header | `app/templates/components/header.html` | Navigation, search, user menu |
| Footer | `app/templates/components/footer.html` | Links, copyright, legal |
| Sidebar | `app/templates/admin/partials/sidebar.html` | Admin nav (desktop + mobile) |
| Flash message | `app/templates/base.html` (inline) | Success/error/notification banner |
| Stat card | `app/templates/admin/dashboard.html` | Numbers, quick metrics |
| Form card | `app/templates/admin/settings.html` | Grouped form sections |
| Table | `app/templates/admin/mail_log.html`, others | Tabular data |
| Badge | Multiple | Status, role, verification |
| Button | Multiple | Primary, secondary, danger, ghost |
| Input | Multiple | Text, number, checkbox, radio, select |
| Vault card | `app/templates/components/vault.html` | Click-to-reveal links |
| Poster grid | `app/templates/public/movies_list.html` | 2:3 aspect ratio cards |
| Review card | `app/templates/public/movie_detail.html` | Rating + user text |

## Design Tokens (Tailwind config)

```js
colors: { ink: "#0F1015", surface: "#181A22", card: "#20232D", accent: "#E50914" }
```

Spacing, radius, and shadows use Tailwind's defaults; there is no separate token file.

## Do's and Don'ts

**Do:**
- Use Tailwind utilities for everything
- Keep cards `bg-surface` on `bg-ink` background
- Use `text-accent` for links and CTAs
- Add `focus:ring-2 focus:ring-accent` to interactive elements
- Use `space-y-*` for vertical rhythm
- Test on mobile (single column) and desktop (multi-column)

**Don't:**
- Don't add component libraries (Bootstrap, Material UI)
- Don't use `!important` (Tailwind utilities are sufficient)
- Don't mix light/dark (dark theme only)
- Don't use animations longer than 200ms
- Don't skip alt text on images
- Don't use inline styles (use utilities)

## References

- Tailwind docs: https://tailwindcss.com/docs
- HTMX docs: https://htmx.org/docs
- WCAG contrast checker: https://webaim.org/resources/contrastchecker/
- `app/static/css/app.css` (actual overrides)
- `app/templates/base.html` (Tailwind config, CDN scripts)
