/**
 * Conjure kitchen-sink Tailwind build.
 *
 * AI-generated page code uses any utility class at runtime, so we ship the
 * full Tailwind utility surface as a static CSS file. The strategy: feed
 * Tailwind a synthetic content file containing every utility class name
 * we want available, with the common variants pre-applied.
 *
 * This avoids the regex-safelist OOM that hits when patterns and variants
 * are cross-multiplied unbounded.
 */
const fs = require('fs');
const path = require('path');

module.exports = {
  content: [path.resolve(__dirname, 'classes.txt')],
  theme: { extend: {} },
  plugins: [],
};
