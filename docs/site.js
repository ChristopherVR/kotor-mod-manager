const menu = document.querySelector('.menu');
const navigation = document.querySelector('#navigation');
const links = [...navigation.querySelectorAll('a')];
const sections = links.map(link => document.querySelector(link.hash));
menu.hidden = false;

function closeMenu() {
  menu.setAttribute('aria-expanded', 'false');
}

menu.addEventListener('click', () => {
  menu.setAttribute('aria-expanded', menu.getAttribute('aria-expanded') !== 'true');
});
document.addEventListener('click', event => {
  if (!menu.contains(event.target)) closeMenu();
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && menu.getAttribute('aria-expanded') === 'true') {
    closeMenu();
    menu.focus();
  }
});
document.addEventListener('focusin', event => {
  if (!event.target.closest('header')) closeMenu();
});

const bar = document.querySelector('header');
function highlightSection() {
  const marker = bar.offsetHeight + 48;
  const atBottom = window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1;
  const active = atBottom ? sections.length - 1
    : sections.findLastIndex(section => section.getBoundingClientRect().top <= marker);
  const current = navigation.querySelector('[aria-current]');
  if (current !== links[active]) {
    current?.removeAttribute('aria-current');
    links[active]?.setAttribute('aria-current', 'location');
  }
}
window.addEventListener('scroll', highlightSection, { passive: true });
window.addEventListener('resize', highlightSection);
highlightSection();

// Wind carries the sparks across the valley, away from the download links.
const embers = document.querySelector('.embers');
const motion = document.querySelector('.motion');
for (let i = 0; i < 44; i++) {
  const spark = document.createElement('i');
  spark.style.left = 43 + Math.random() * 59 + '%';
  spark.style.top = 47 + Math.random() * 68 + '%';
  spark.style.setProperty('--size', 1 + Math.random() * 2 + 'px');
  spark.style.setProperty('--time', 5 + Math.random() * 7 + 's');
  spark.style.setProperty('--delay', Math.random() * -12 + 's');
  embers.append(spark);
}
if ('IntersectionObserver' in window) {
  const visibility = new IntersectionObserver(([entry]) => {
    embers.classList.toggle('offscreen', !entry.isIntersecting);
  });
  visibility.observe(sections[0]);
}
motion.hidden = false;
motion.addEventListener('click', () => {
  const paused = sections[0].classList.toggle('paused');
  motion.setAttribute('aria-label', paused ? 'Resume animation' : 'Pause animation');
  motion.querySelector('use').setAttribute('href', paused ? '#play' : '#pause');
});

const preview = document.querySelector('.preview');
const screenshot = preview.querySelector('img');
const choices = document.querySelectorAll('.screens button');
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
const description = document.createElement('p');
description.className = 'description';
description.setAttribute('aria-live', 'polite');
description.textContent = choices[0].querySelector('span').textContent;
document.querySelector('.screens').after(description);

choices.forEach((choice, index) => {
  choice.addEventListener('keydown', event => {
    const directions = { ArrowUp: -1, ArrowLeft: -1, ArrowRight: 1, ArrowDown: 1 };
    const step = directions[event.key];
    if (!step) return;
    event.preventDefault();
    const next = choices[(index + step + choices.length) % choices.length];
    next.focus();
    next.click();
  });
  choice.addEventListener('click', () => {
    if (choice.getAttribute('aria-pressed') === 'true') return;
    choices.forEach(button => button.setAttribute('aria-pressed', button === choice));
    const title = choice.firstChild.textContent.trim();
    description.textContent = choice.querySelector('span').textContent;
    preview.href = 'images/' + choice.dataset.image;
    screenshot.src = preview.href;
    screenshot.alt = title + ' screen';
    if (!reducedMotion.matches) {
      screenshot.animate([{ opacity: .35, transform: 'translateX(10px)' }, {}], {
        duration: 350, easing: 'ease-out'
      });
    }
  });
});

// Keep the full-size image links usable without JavaScript.
const viewer = document.querySelector('dialog');
const image = viewer.querySelector('img');
const caption = document.querySelector('#caption');
document.querySelectorAll('.preview, .demos a, .example').forEach(link => {
  link.addEventListener('click', event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    image.src = link.href;
    caption.textContent = link === preview ? screenshot.alt : link.textContent.trim();
    viewer.showModal();
  });
});
viewer.addEventListener('click', event => {
  if (event.target === viewer || event.target.closest('button')) viewer.close();
});
viewer.addEventListener('close', () => image.removeAttribute('src'));
