// Local extension for the stock go2rtc 1.10.0 stream.html
(() => {
  'use strict';
  const allowed = 'https://f452540cb96c8191a1182b8c8f4ae68f--3000--preview.chatgpt.site';
  const sources = new URLSearchParams(location.search).getAll('src');
  if (location.origin !== 'http://127.0.0.1:1984' || parent === self ||
      sources.length !== 1 || !/^view-0[123]$/.test(sources[0])) return;
  let busy = false, lastTime = -1, changed = 0;
  // A transferable snapshot avoids creating a second bitmap from an HTML
  // canvas on every request. Keep the original path for older players.
  let surface, ctx;
  function setup(fast) {
    if (fast && typeof OffscreenCanvas === 'function' &&
        typeof OffscreenCanvas.prototype.transferToImageBitmap === 'function') {
      try {
        surface = new OffscreenCanvas(1,1);
        ctx = surface.getContext('2d', {alpha:false});
        if (ctx) return;
      } catch {}
    }
    surface = document.createElement('canvas');
    ctx = surface.getContext('2d', {alpha:false});
  }
  setup(true);
  // Presentation metadata is local to this player. Keep the short history
  // only while timing has been requested. No camera frames are retained.
  let watched, until = 0, presented = [];
  function stamp(v) {
    if (!v.requestVideoFrameCallback || typeof VideoFrame !== 'function') return;
    until = performance.now()+1500;
    if (watched === v) return;
    watched = v;
    presented = [];
    function record(now, meta) {
      if (watched !== v) return;
      if (now > until) { watched = null; presented = []; return; }
      if (Number.isFinite(meta.presentationTime) && Number.isFinite(meta.mediaTime)) {
        presented.unshift({media:meta.mediaTime, time:meta.presentationTime});
        if (presented.length > 4) presented.pop();
      }
      v.requestVideoFrameCallback(record);
    }
    v.requestVideoFrameCallback(record);
  }
  function copy(v,w,h,timing,afterMedia) {
    if (timing) {
      // Hidden players can have no compositor callbacks. In that case the
      // parent explicitly measures arrival. Never invent a capture time.
      let frame;
      try {
        stamp(v);
        if (typeof VideoFrame === 'function') {
          frame = new VideoFrame(v);
          const now = performance.now(), media = frame.timestamp/1e6;
          // Polling can be faster than decoding. Do not resize or transfer
          // a frame the requester already has. Never use currentTime here.
          if (media === afterMedia) return null;
          const match = presented.find(s=>Math.abs(s.media-media)<.002 &&
            s.time<=now && now-s.time<=250);
          ctx.drawImage(frame,0,0,w,h);
          if (match) return {clock:'display', time:performance.timeOrigin+match.time, media};
          // Hidden players may have no compositor callbacks. The exact
          // decoded PTS still lets the room reject repeated frames even
          // while currentTime is advancing between two camera exposures.
          return {clock:'arrival',media};
        }
      } catch {} // VideoFrame is optional even on a supported browser.
      finally { frame?.close(); }
    }
    ctx.drawImage(v,0,0,w,h);
    return {clock:'arrival',media:v.currentTime};
  }
  function buffered(v) {
    // This is playable video ahead of the playhead, not shutter latency.
    // Only count the contiguous interval containing the displayed time.
    try {
      const ranges = v.buffered, t = v.currentTime;
      for (let i = ranges.length-1; i >= 0; i--) {
        if (ranges.start(i) <= t && t <= ranges.end(i)) return 1000*(ranges.end(i)-t);
      }
    } catch {}
    return null;
  }
  // Only the active room's timed stream can request catch-up. go2rtc's
  // Chromium player otherwise tolerates up to two seconds of queued video.
  // Never seek a file, a paused player, another transport, or across gaps.
  let backlog = null, nextSeek = 0, catchups = 0;
  function catchUp(v) {
    const now = performance.now(), player = v.parentElement;
    if (now < nextSeek || v.seeking || v.paused || v.readyState < 3 ||
        player?.mode !== 'mse' || !/^video\/mp4/i.test(player.mseCodecs||'') ||
        !v.currentSrc.startsWith('blob:') || !/Chrom(e|ium)\//.test(navigator.userAgent)) {
      backlog = null;
      return false;
    }
    try {
      const ranges = v.buffered, i = ranges.length-1;
      if (i<0 || v.currentTime < ranges.start(i) || ranges.end(i)-v.currentTime < .48) {
        backlog = null;
        return false;
      }
      const end = ranges.end(i);
      // A single network burst or a frozen source is insufficient evidence.
      if (!backlog || backlog.url !== v.currentSrc || now-backlog.when > 850 || end < backlog.end) {
        backlog = {url:v.currentSrc,when:now,end};
        return false;
      }
      if (now-backlog.when < 180 || end-backlog.end < .14) return false;
      backlog = null;
      nextSeek = now + 6000;
      v.currentTime = end - .28;
      presented = [];
      catchups++;
      return true;
    } catch { return false; }
  }
  window.addEventListener('message', async e => {
    if (e.source !== parent || e.origin !== allowed || e.data?.op !== 'rv.frame.1' ||
        e.data.id !== sources[0] || e.ports.length !== 1) return;
    const port = e.ports[0];
    const v = document.querySelector('video-stream video');
    if (e.data.probe) { port.postMessage('ready'); port.close(); return; }
    if (v && v.currentTime !== lastTime) { lastTime = v.currentTime; changed = performance.now(); }
    if (busy || !v || v.readyState < 2 || v.paused || performance.now()-changed > 2300) {
      backlog = null;
      port.postMessage('waiting'); port.close(); return;
    }
    busy = true;
    try {
      const start = performance.now();
      const timing = e.data.timing === true;
      if (timing && e.data.liveEdge === true && (v.seeking || catchUp(v))) {
        port.postMessage('waiting');
        return;
      }
      const w = Math.min(v.videoWidth, e.data.detail ? 1050 : 800);
      const h = Math.round(w*v.videoHeight/v.videoWidth);
      if (surface.width!==w || surface.height!==h) { surface.width=w; surface.height=h; }
      const meta = copy(v,w,h,timing,e.data.afterMedia);
      if (!meta) { port.postMessage('unchanged'); return; }
      if (timing) { meta.bufferMs = buffered(v); meta.catchups = catchups; }
      let image;
      try {
        image = surface.transferToImageBitmap ? surface.transferToImageBitmap() : await createImageBitmap(surface);
        if (timing) meta.copyMs = performance.now()-start;
        port.postMessage(timing ? {image,...meta} : image,[image]);
      } catch (err) {
        image?.close();
        if (surface.transferToImageBitmap) setup(false);
        throw err;
      }
    } catch { port.postMessage('waiting'); }
    finally { busy = false; port.close(); }
  });
})();
