'use strict';

(() => {
  const motion = window.matchMedia('(prefers-reduced-motion: reduce)');
  const sparkColors = ['#ffb22d', '#f96c9c', '#4fc4f2', '#a68aff', '#37bf9e'];
  let finishLastLaunch = null;

  function make(className, tag = 'div') {
    const node = document.createElement(tag);
    node.className = className;
    return node;
  }

  function sprite(className, file) {
    const image = make(className, 'img');
    image.src = './animations/' + file;
    image.alt = '';
    image.draggable = false;
    return image;
  }

  function clamp(value, low, high) {
    return Math.min(high, Math.max(low, value));
  }

  window.playWishLaunch = (origin) => {
    if (motion.matches || !origin?.isConnected) return;
    finishLastLaunch?.();

    const viewport = window.visualViewport;
    const left = viewport?.offsetLeft ?? 0;
    const top = viewport?.offsetTop ?? 0;
    const width = viewport?.width ?? window.innerWidth;
    const height = viewport?.height ?? window.innerHeight;
    const margin = Math.min(58, width / 4, height / 5);
    const bounds = origin.getBoundingClientRect();
    const startX = clamp(bounds.left + bounds.width / 2, left + margin, left + width - margin);
    const startY = clamp(bounds.top + bounds.height / 2, top + 2 * margin, top + height - margin);
    const direction = startX <= left + width * .56 ? 1 : -1;
    const endX = clamp(startX + direction * Math.min(width * .24, 210), left + margin, left + width - margin);
    const endY = clamp(Math.min(startY - height * .32, top + height * .31), top + margin, startY);
    const travelX = endX - startX;
    const travelY = endY - startY;
    const heading = Math.atan2(travelY, travelX) * 180 / Math.PI;

    const effect = make('wish-launch');
    effect.setAttribute('aria-hidden', 'true');
    effect.style.setProperty('--wish-start-x', startX + 'px');
    effect.style.setProperty('--wish-start-y', startY + 'px');
    effect.style.setProperty('--wish-travel-x', travelX + 'px');
    effect.style.setProperty('--wish-travel-y', travelY + 'px');
    effect.style.setProperty('--wish-end-x', endX + 'px');
    effect.style.setProperty('--wish-end-y', endY + 'px');
    effect.style.setProperty('--wish-heading', heading + 'deg');

    const flight = make('wish-launch-flight');
    const rocket = make('wish-launch-direction');
    rocket.append(make('wish-launch-trail'), sprite('wish-launch-rocket', 'rocket.png'));
    flight.append(rocket);

    const burst = make('wish-launch-burst');
    const fireworks = sprite('wish-launch-fireworks', 'fireworks.png');
    burst.append(make('wish-launch-halo'), fireworks);
    const sparkReach = Math.min(width * .24, height * .22, 148);
    for (let index = 0; index < 14; index++) {
      const spark = make('wish-launch-spark', 'span');
      spark.style.setProperty('--wish-spark-angle', index * 360 / 14 + 'deg');
      spark.style.setProperty('--wish-spark-distance', sparkReach * (.72 + index % 3 * .14) + 'px');
      spark.style.setProperty('--wish-spark-color', sparkColors[index % sparkColors.length]);
      burst.append(spark);
    }

    effect.append(flight, burst);
    function finish() {
      window.clearTimeout(timeout);
      motion.removeEventListener('change', handleMotion);
      effect.remove();
      if (finishLastLaunch === finish) finishLastLaunch = null;
    }
    function handleMotion(event) {
      if (event.matches) finish();
    }
    const timeout = window.setTimeout(finish, 3500);
    finishLastLaunch = finish;
    motion.addEventListener('change', handleMotion);
    fireworks.addEventListener('animationend', finish, { once: true });
    document.body.append(effect);
  };
})();
