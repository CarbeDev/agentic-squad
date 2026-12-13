// The home page: four scroll-driven scenes, one camera language.
import { gsap } from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { factory } from './factory';
import { crew } from './crew';
import { human } from './human';
import { ending } from './ending';

gsap.registerPlugin(ScrollTrigger);
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const base = import.meta.env.BASE_URL;

crew(base, reduce);
human(base, reduce);
ending(reduce);
if (!reduce) factory();
