// Scenes 4 and 5: the same factory at dawn, then the kit itself, a model-kit box on a
// workbench and its unfolded instruction sheet.
import { gsap } from 'gsap';

export function ending(reduce: boolean) {
  if (reduce) {
    document.querySelectorAll('#dawn [data-n], #kit [data-k="open"]').forEach((el) => el.remove());
    return;
  }
  const $ = (s: string, r: ParentNode = document) => r.querySelector(s) as HTMLElement;
  const $$ = (s: string, r: ParentNode = document) => [...r.querySelectorAll<HTMLElement>(s)];

  /* ---------- dawn ---------- */
  const dawn = $('#dawn-stage');
  const D = (i: number) => $(`[data-d="${i}"]`, dawn);
  const N = (i: number) => $(`[data-n="${i}"]`, dawn);
  gsap.set($$('[data-d]', dawn), { opacity: 0 });
  gsap.set('.dawn-copy', { opacity: 0, y: 24 });

  gsap.fromTo(dawn, { opacity: 0 }, { opacity: 1, ease: 'power1.inOut',
    scrollTrigger: { trigger: '#dawn', start: 'top top', end: 'top -80%', scrub: 0.6 } });
  gsap.timeline({ defaults: { ease: 'none', force3D: true },
    scrollTrigger: { trigger: '#dawn', start: 'top -40%', end: 'bottom bottom', scrub: 0.8 } })
    // the camera keeps pulling back, slowly
    .fromTo($('.dawn-frame'), { scale: 1.12 }, { scale: 1, duration: 6 }, 0)
    // sunrise, back to front: sky first, the foreground last
    .to(D(0), { opacity: 1, duration: 1.6 }, 0.2)
    .to(D(1), { opacity: 1, duration: 1.6 }, 0.7)
    .to(D(2), { opacity: 1, duration: 1.6 }, 1.2)
    .to(D(3), { opacity: 1, duration: 1.4 }, 1.6)
    .to(D(5), { opacity: 1, duration: 1.4 }, 2.0)
    .to([N(3), N(4)], { opacity: 0, duration: 0.6 }, 3.0)
    .to('.dawn-copy', { opacity: 1, y: 0, duration: 0.8, ease: 'power2.out' }, 2.6);

  /* ---------- the kit ---------- */
  const kit = $('#kit-stage');
  const open = $('[data-k="open"]', kit);
  if (open) gsap.set(open, { opacity: 0 });
  gsap.set('.box-frame', { xPercent: -50, yPercent: -50 });
  gsap.set('.sheet-frame', { xPercent: -50, yPercent: -40, opacity: 0, scale: 1.18 });
  gsap.set('.sheet-steps li', { opacity: 0, y: 14 });
  gsap.set('.kit-cta', { opacity: 0, y: 20 });

  gsap.fromTo(kit, { opacity: 0 }, { opacity: 1, ease: 'power1.inOut',
    scrollTrigger: { trigger: '#kit', start: 'top top', end: 'top -80%', scrub: 0.6 } });
  const tl = gsap.timeline({ defaults: { ease: 'none', force3D: true },
    scrollTrigger: { trigger: '#kit', start: 'top -30%', end: 'bottom bottom', scrub: 0.8 } })
    // a slow push-in on the box; its lid comes off
    .fromTo('.box-frame', { scale: 1.04 }, { scale: 1.16, duration: 3.6 }, 0);
  if (open) tl.to(open, { opacity: 1, duration: 1.4, ease: 'power1.inOut' }, 0.9);
  tl
    // the camera tilts down past the box onto the bench, where the instruction sheet lies
    .to('.kit-copy', { opacity: 0, y: -30, duration: 0.6 }, 2.6)
    .to('.box-frame', { yPercent: -75, scale: 1.3, duration: 1.4, ease: 'power1.inOut' }, 2.7)
    .to('.sheet-frame', { opacity: 1, scale: 1, yPercent: -50, duration: 1.4, ease: 'power1.inOut' }, 2.7);
  const steps = $$('.sheet-steps li');
  if (matchMedia('(max-aspect-ratio: 1/1)').matches) {
    // portrait: one panel fits the screen, so the camera slides from panel to panel
    const PANELS = [20.7, 50.1, 79.3]; // centre of each printed panel, in % of the sheet
    gsap.set('.sheet-frame', { xPercent: -PANELS[0] });
    steps.forEach((li, i) => {
      const at = 4.0 + i * 1.3;
      if (i > 0) tl.to('.sheet-frame', { xPercent: -PANELS[i], duration: 0.8, ease: 'power1.inOut' }, at - 0.8);
      tl.to(li, { opacity: 1, y: 0, duration: 0.45, ease: 'power2.out' }, at);
    });
    // last, the sheet slides up to make room for the way in
    tl.to('.sheet-frame', { yPercent: -62, duration: 0.8, ease: 'power1.inOut' }, 4.0 + 2 * 1.3 + 0.6)
      .to('.kit-cta', { opacity: 1, y: 0, duration: 0.6, ease: 'power2.out' }, '>-0.3')
      .to({}, { duration: 0.8 });
  } else {
    // the three steps, read in order; then the sheet slides up to make room for the way in
    tl.to(steps, { opacity: 1, y: 0, duration: 0.45, stagger: 0.4, ease: 'power2.out' }, 4.0)
      .to('.sheet-frame', { yPercent: -57, duration: 0.8, ease: 'power1.inOut' }, 5.4)
      .to('.kit-cta', { opacity: 1, y: 0, duration: 0.6, ease: 'power2.out' }, 5.9)
      .to({}, { duration: 0.8 });
  }
}
