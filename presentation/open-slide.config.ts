import type { OpenSlideConfig } from '@open-slide/core';

const openSlideConfig: OpenSlideConfig = {
  // GitHub Pages serves the site under /<repo>/; CI sets OPEN_SLIDE_BASE. Local dev stays at /.
  base: process.env.OPEN_SLIDE_BASE ?? '/',
};

export default openSlideConfig;
