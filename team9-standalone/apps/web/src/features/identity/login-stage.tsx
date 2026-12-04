import React, {useEffect, useRef} from 'react';
import {drawStage, introSeconds, restClock, type StageView} from './login-stage-scene.ts';

const restPitch = .07;

/**
 * Decorative canvas beside the sign-in form. It follows the pointer slightly, quickens while a
 * sign-in request is in flight (`active`), stops while the tab is hidden, and holds one settled
 * frame when the system asks for reduced motion.
 */
export function LoginStage({active = false}: {active?: boolean}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const busy = useRef(active);
  useEffect(() => {busy.current = active;}, [active]);
  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext('2d');
    if (!canvas || !context) return;
    const still = window.matchMedia('(prefers-reduced-motion: reduce)');
    const view: StageView = {width: 0, height: 0, ratio: 1, yaw: 0, pitch: restPitch};
    const pointer = {x: 0, y: 0};
    let intro = 0, clock = 0, request = 0, previous = 0;
    const paint = () => {
      if (!view.width || !view.height) return;
      context.setTransform(view.ratio, 0, 0, view.ratio, 0, 0);
      if (still.matches) drawStage(context, {...view, yaw: 0, pitch: restPitch}, Infinity, restClock);
      else drawStage(context, view, intro, clock);
    };
    const step = (now: number) => {
      const delta = Math.min(.05, Math.max(0, (now - previous) / 1000));
      previous = now;
      intro += delta;
      if (intro >= introSeconds) clock += delta * (busy.current ? 2.6 : 1);
      const settle = 1 - Math.exp(-delta * 5);
      view.yaw += (pointer.x * .12 + Math.sin(now / 4200) * .025 - view.yaw) * settle;
      view.pitch += (restPitch - pointer.y * .05 - view.pitch) * settle;
      paint();
      request = requestAnimationFrame(step);
    };
    const run = () => {
      cancelAnimationFrame(request);
      if (still.matches || document.hidden) {paint(); return;}
      previous = performance.now();
      request = requestAnimationFrame(step);
    };
    const fit = () => {
      const box = canvas.getBoundingClientRect();
      view.ratio = Math.min(window.devicePixelRatio || 1, 2);
      view.width = box.width; view.height = box.height;
      canvas.width = Math.round(box.width * view.ratio); canvas.height = Math.round(box.height * view.ratio);
      paint();
    };
    const track = (event: PointerEvent) => {
      pointer.x = event.clientX / window.innerWidth * 2 - 1;
      pointer.y = event.clientY / window.innerHeight * 2 - 1;
    };
    const observer = new ResizeObserver(fit);
    observer.observe(canvas);
    window.addEventListener('pointermove', track, {passive: true});
    document.addEventListener('visibilitychange', run);
    still.addEventListener('change', run);
    fit();
    run();
    return () => {
      cancelAnimationFrame(request);
      observer.disconnect();
      window.removeEventListener('pointermove', track);
      document.removeEventListener('visibilitychange', run);
      still.removeEventListener('change', run);
    };
  }, []);
  return <div className="login-stage" aria-hidden="true"><canvas ref={canvasRef}/></div>;
}
