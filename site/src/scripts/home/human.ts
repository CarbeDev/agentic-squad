// Scene 3: the human moment. A hand pulls the lever, the signal turns green, and the
// whole scene (signal, cabin, rails, robots) takes the green light.
import { gsap } from 'gsap';

export function human(base: string, reduce: boolean) {
  const stage = document.getElementById('human-stage') as HTMLElement;
  const frame = document.createElement('div');
  frame.className = 'frame';
  stage.prepend(frame);

  const layer = (name: string, src: string, alt = '') => {
    const img = new Image();
    img.className = 'layer'; img.src = src; img.alt = alt; img.dataset.h = name;
    return img;
  };
  // Le plan de la cabine (cabine, signal, leviers) bouge d'un bloc ; le levier tenu pivote dedans.
  const plane = document.createElement('div');
  plane.className = 'plane';
  plane.append(
    layer('box', `${base}img/human-1.webp`),
    layer('green', `${base}img/human-1g.webp`),
    layer('levers', `${base}img/human-3b.webp`),
    layer('lever', `${base}img/human-lever.webp`),
  );
  frame.append(
    layer('back', `${base}img/human-0.webp`),
    plane,
    layer('line', `${base}img/human-2.webp`, 'A small paper wagon stopped at a red signal, little robots waiting beside it'),
    layer('linegreen', `${base}img/human-2g.webp`),
    layer('hand', `${base}img/human-4.webp`, 'A human hand pulling the switch lever'),
  );
  const H = (n: string) => frame.querySelector(`[data-h="${n}"]`) as HTMLElement;
  stage.querySelectorAll('.glow').forEach((g) => frame.insertBefore(g, H('line')));
  H('green').style.opacity = 0;
  H('linegreen').style.opacity = 0;

  if (reduce) return;

  // Axe du levier tenu, en % du cadre (mesuré sur l'image source 2720x1530).
  const PIVOT = '70% 63.7%';
  const PULL = 16; // degrés
  gsap.set([H('lever'), H('hand')], { transformOrigin: PIVOT, force3D: true });
  // keep every moving plane on the GPU for the whole scene: no switch between 2D and 3D
  // rendering when a tween starts or ends (that switch re-rasterises and makes edges flicker)
  gsap.set([plane, H('back'), H('line'), H('linegreen')], { force3D: true });

  // cross-fade from the workshop: the whole scene fades in during the first screen of scroll,
  // the camera already drifting so the cut never feels static
  gsap.fromTo(stage, { opacity: 0 }, { opacity: 1, ease: 'power1.inOut',
    scrollTrigger: { trigger: '#human', start: 'top top', end: 'top -85%', scrub: 0.6 } });
  const tl = gsap.timeline({ defaults: { ease: 'none', force3D: true },
    scrollTrigger: { trigger: '#human', start: 'top -40%', end: 'bottom bottom', scrub: 0.8 } })
    // la caméra recule lentement : chaque plan à sa profondeur
    .fromTo(H('back'), { scale: 1.08 }, { scale: 1, duration: 5 }, 0)
    .fromTo(plane,     { scale: 1.2, xPercent: 4 }, { scale: 1, xPercent: 0, duration: 5 }, 0)
    .fromTo([H('line'), H('linegreen')], { scale: 1.35, xPercent: -6 }, { scale: 1, xPercent: 0, duration: 5 }, 0)
    .fromTo('.glow.red', { opacity: 0.15 }, { opacity: 1, duration: 1.2 }, 0)
    // la main entre dans le cadre et saisit le levier
    .fromTo(H('hand'), { xPercent: 60, yPercent: -12, rotate: -8 }, { xPercent: 0, yPercent: 0, rotate: 0, duration: 2.6, ease: 'power2.out' }, 0.6)
    // elle le tire : main et levier pivotent ensemble autour de l'axe
    .to([H('lever'), H('hand')], { rotate: PULL, duration: 0.6, ease: 'power1.inOut' }, 3.2)
    // le signal passe au vert
    .to('.glow.red', { opacity: 0, duration: 0.15 }, 3.75)
    // the whole scene turns green: signal, box wall, rails, wagon and robots
    .to(['.glow.green', H('green'), H('linegreen')], { opacity: 1, duration: 0.2 }, 3.75)
    .to('.human-copy .before', { opacity: 0, y: -30, duration: 0.4 }, 3.6)
    .fromTo('.human-copy .after', { opacity: 0, y: 30 }, { opacity: 1, y: 0, duration: 0.4 }, 3.9)
    // elle lâche le levier (qui reste tiré) et se retire
    .to(H('hand'), { xPercent: 70, yPercent: -14, rotate: PULL - 10, duration: 1.2, ease: 'power2.in' }, 4.4);

  // Portrait screens cannot show the signal and the lever at once: the camera starts on the
  // red signal, pans to the hand on the lever, and comes back to the signal as it turns green.
  if (matchMedia('(max-aspect-ratio: 1/1)').matches) {
    // xPercent = -(point of the frame kept at the screen's centre)
    gsap.set(frame, { left: '50%', x: 0, y: 0, xPercent: -38, yPercent: -50 });
    tl.to(frame, { xPercent: -68, duration: 1.2, ease: 'power1.inOut' }, 0.5)
      .to(frame, { xPercent: -42, duration: 1, ease: 'power1.inOut' }, 3.9);
  }
}
