// Scene 1+2: the factory at night. One camera pushes through a window of the shed,
// settles inside the workshop, then travels along the production line.
import { gsap } from 'gsap';

export function factory() {
  const F = (n: string) => document.querySelector(`#factory [data-l="${n}"]`);
  const P = (n: string) => document.querySelector(`#factory [data-p="${n}"]`);
  const back = document.querySelector('.hero-back') as HTMLElement;
  const front = document.querySelector('.hero-front') as HTMLElement;
  const lineWin = document.querySelector('.line-window') as HTMLElement;
  const track = document.querySelector('.line-track') as HTMLElement;

  // The two lit windows of the small shed, cut out of the factory layer (in % of the 16:9 frame).
  const W1 = [54.743, 69.281, 59.559, 74.967];
  const W2 = [60.993, 69.967, 66.085, 75.752];          // the one we fly through
  const C = [(W2[0] + W2[2]) / 2, (W2[1] + W2[3]) / 2];  // camera target
  const ROOM = [W1[0] - 0.4, W1[1] - 0.6, W2[2] + 0.4, W2[3] + 0.6]; // where the room can show
  const ZMAX = 30;    // how far the facade grows: its window ends up larger than the screen
  const DEPTH = 0.45; // the room is deeper: it grows as Z^DEPTH while the facade grows as Z
  const S0 = 0.4;     // room scale seen from afar
  const A = [30, 60]; // point of the room (in % of the panorama) seen at the window centre
  // closeness to the lens of each plane of the outside view (factory = 1)
  const DEPTHS: [string, number][] = [['sky', 0.04], ['hills', 0.2], ['factory', 1], ['signal', 1.25], ['front', 1.5]];

  const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
  const ease = gsap.parseEase('power2.inOut');
  const travel = () => -(track.offsetWidth - innerWidth);

  // One camera, two phases: push through the window (t 0→1), then settle on the line (t 1→2).
  const cam = { t: 0 };
  const render = () => {
    const f = front.getBoundingClientRect();
    const fx = (x: number) => f.left + f.width * x / 100, fy = (y: number) => f.top + f.height * y / 100;
    const cx = fx(C[0]), cy = fy(C[1]);
    const tw = track.offsetWidth, th = track.offsetHeight;
    const t1 = Math.min(cam.t, 1);
    const Z = Math.pow(ZMAX, Math.pow(t1, 1.6));     // slow start, accelerating push
    // facade: scales around the window centre, then fades and blurs as it leaves the frame
    const gone = gsap.utils.clamp(0, 1, (Z - 18) / (ZMAX - 18));
    // one camera: every plane grows around the same point, by its closeness to the lens
    for (const [n, d] of DEPTHS) gsap.set(F(n), { scale: Math.pow(Z, d), transformOrigin: `${C[0]}% ${C[1]}%` });
    gsap.set(front, { opacity: 1 - gone, filter: `blur(${gone * 6}px)` });
    gsap.set(back, { opacity: 1 - gsap.utils.clamp(0, 1, (Z - 4) / 8) });
    // room: deeper, so it grows slower, pinned on the window centre
    const sIn = S0 * Math.pow(Z, DEPTH);
    let s = sIn, x = cx - tw * A[0] / 100 * sIn, y = cy - th * A[1] / 100 * sIn;
    if (cam.t > 1) { // settle on the production line
      const q = ease(Math.min(cam.t - 1, 1));
      s = lerp(sIn, 1, q); x = lerp(x, 0, q); y = lerp(y, 0, q);
    }
    if (cam.t >= 2) gsap.set(track, { scale: 1, y: 0, transformOrigin: '0 0' }); // the travelling shot owns x
    else gsap.set(track, { scale: s, x, y, transformOrigin: '0 0' });
    track.style.setProperty('--outside', String(1 - gone));
    lineWin.classList.toggle('inside', cam.t > 1.4);
    // the room only shows behind the shed's windows (the facade covers the wall between them)
    const r = [cx + Z * (fx(ROOM[0]) - cx), cy + Z * (fy(ROOM[1]) - cy), cx + Z * (fx(ROOM[2]) - cx), cy + Z * (fy(ROOM[3]) - cy)];
    lineWin.style.clipPath = gone >= 1 ? 'none'
      : `inset(${Math.max(0, r[1])}px ${Math.max(0, innerWidth - r[2])}px ${Math.max(0, innerHeight - r[3])}px ${Math.max(0, r[0])}px)`;
  };
  // Re-render the camera whenever its position changed: scrolling down, up, or jumping
  // straight to a restored scroll position on reload (where tween callbacks are skipped).
  let lastT = -1;
  gsap.ticker.add(() => { if (cam.t !== lastT) { lastT = cam.t; render(); } });
  addEventListener('resize', () => { lastT = -1; });

  gsap.timeline({ defaults: { ease: 'none' },
    scrollTrigger: { trigger: '#factory', start: 'top top', end: 'bottom bottom', scrub: 0.8, invalidateOnRefresh: true } })
    .to('.hero-copy', { yPercent: -60, opacity: 0, duration: 0.5 }, 0)
    .fromTo(cam, { t: 0 }, { t: 2, duration: 2.6, immediateRender: true }, 0)
    // travel along the line; the back wall lags, the floor leads
    .fromTo(track, { x: 0 }, { x: travel, duration: 8, immediateRender: false }, 2.6)
    .fromTo(P('wall'),  { xPercent: -2 }, { xPercent: 4, duration: 8 }, 2.6)
    .fromTo(P('floor'), { xPercent: 1 }, { xPercent: -3, duration: 8 }, 2.6);

  // statements, timed on the stations they talk about
  const st = gsap.utils.toArray<HTMLElement>('.statement');
  const at: [number, number][] = [[2.4, 4.3], [4.7, 6.8], [7.3, 9.8]];
  const tlS = gsap.timeline({ scrollTrigger: { trigger: '#factory', start: 'top top', end: 'bottom bottom', scrub: 0.4 } });
  tlS.set({}, {}, 10.6);
  st.forEach((el, i) => {
    tlS.fromTo(el, { opacity: 0, y: 30, fontVariationSettings: '"wdth" 62' },
                   { opacity: 1, y: 0, fontVariationSettings: '"wdth" 125', duration: 0.5, ease: 'power2.out' }, at[i][0])
       .to(el, { opacity: 0, y: -20, duration: 0.4 }, at[i][1]);
  });
}
