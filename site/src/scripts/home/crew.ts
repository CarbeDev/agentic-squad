// The workshop crew: paper robots cut out of the panorama, animated like stop-motion
// puppets (2 to 3 poses each). They keep their own pace, whatever the scroll speed.
import { gsap } from 'gsap';
import bots from '../../data/bots.json';

type Bot = { name: string; left: number; top: number; width: number; height: number; poses?: string[] };
// how long each robot holds a pose, in ms
const PACE: Record<string, number> = { sorter: 520, writer: 240, reviewer: 900, tester: 700, packer: 640, checker: 820, shipper: 1000 };

export function crew(base: string, reduce: boolean) {
  const track = document.querySelector('.line-track') as HTMLElement;
  const floor = track.querySelector('[data-p="floor"]');
  const crew: Record<string, HTMLImageElement[]> = {};
  for (const b of bots as Bot[]) {
    crew[b.name] = (b.poses ?? [b.name]).map((p, i) => {
      const img = new Image();
      img.src = `${base}img/bots/${p}.webp`; img.alt = ''; img.className = 'bot'; img.decoding = 'async';
      img.style.opacity = i === 0 ? '1' : '0';
      Object.assign(img.style, { left: `${b.left}%`, top: `${b.top}%`, width: `${b.width}%`, height: `${b.height}%` });
      track.insertBefore(img, floor);
      return img;
    });
  }
  if (reduce) return;

  const t0 = performance.now();
  gsap.ticker.add(() => {
    const t = performance.now() - t0;
    for (const [name, imgs] of Object.entries(crew)) {
      if (name === 'letters') { // letters tumbling down the chute, 8 frames a second
        const f = Math.floor(t / 125) % 8;
        gsap.set(imgs, { yPercent: f - 4, rotate: 5 * Math.sin((f / 8) * 2 * Math.PI) });
        continue;
      }
      if (imgs.length < 2) continue;
      const k = Math.floor(t / PACE[name]) % imgs.length;
      imgs.forEach((img, i) => { img.style.opacity = i === k ? '1' : '0'; });
    }
  });
}
