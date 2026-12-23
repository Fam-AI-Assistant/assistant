// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// How gev_globe.py starts God's Eye View: with God's Eye View's own settings,
// and two things added. Nothing in its folder is changed.
//
//   the steering   its page loads gev_steer.js, from beside this file, as one of
//                  its own scripts, so it can move the globe with the app's own
//                  parts. Where our page isn't holding the globe, all it does is
//                  say that somebody's looking, which our page's server is told.
//   the door       it answers only this Mac, on the port it was given, and turns
//                  away whatever a website somebody is visiting asks of it. The
//                  tool it's served with can open a file in an editor, for
//                  whoever is writing the app; nobody is here, so that's shut.
//                  So are its voice and its written summary, which cost money
//                  by the use: the assistant has a voice, and nobody asked.
import { fileURLToPath, pathToFileURL } from 'node:url';

const { GLOBE_FOLDER, GLOBE_PORT, GLOBE_PAGE } = process.env;
if (!GLOBE_FOLDER || !GLOBE_PORT || !GLOBE_PAGE) throw new Error('This is started by assistant/gev_globe.py.');
const STEER = fileURLToPath(new URL('./gev_steer.js', import.meta.url));

export function turnedAway(url, headers) {
  const path = String(url || '');
  return headers['sec-fetch-site'] === 'cross-site' || path.startsWith('//')
    || /^\/(?:__open-in-editor|api\/realtime|api\/openai)(?![\w-])/i.test(path);
}

function ours() {
  return {
    name: 'the-assistants-globe',
    enforce: 'pre',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (req.url === '/assistant-seen' && req.method === 'POST' && req.headers['sec-fetch-site'] === 'same-origin') {
          fetch(`${GLOBE_PAGE}/seen`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"seen":true}' }).catch(() => {});
          res.writeHead(204);
          return res.end();
        }
        if (!turnedAway(req.url, req.headers)) return next();
        res.writeHead(403, { 'Content-Type': 'text/plain' });
        return res.end('Not from here.');
      });
    },
    transformIndexHtml: {
      order: 'post',
      handler: () => [{ tag: 'script', injectTo: 'body', attrs: { type: 'module', src: `/@fs${encodeURI(STEER)}?page=${encodeURIComponent(GLOBE_PAGE)}` } }],
    },
  };
}

const its = (await import(pathToFileURL(`${GLOBE_FOLDER}/vite.config.js`).href)).default;

export default async (env) => {
  const config = typeof its === 'function' ? await its(env) : its;
  const server = config.server || {};
  const fs = server.fs || {};
  return {
    ...config,
    plugins: [ours(), ...(config.plugins || [])],
    clearScreen: false,
    // Naming what may be read takes away the usual answer, its own folder, so that's named too.
    server: { ...server, host: '127.0.0.1', port: Number(GLOBE_PORT), strictPort: true, open: false,
      fs: { ...fs, allow: [...(fs.allow || [GLOBE_FOLDER]), STEER] } },
  };
};
