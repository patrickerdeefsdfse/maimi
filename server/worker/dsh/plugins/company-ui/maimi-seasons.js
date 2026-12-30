/* Megmeet Desktop Chat - Festival Decorations
 * Exposes window.renderFestival(root, mode)
 * mode: 'christmas' | 'spring' | 'off'
 * Zero external dependencies. Safe cleanup on mode switch.
 */
(function (global) {
  'use strict';

  var LAYER_CLASS = 'mm-festival-layer';
  var HOST_CLASS = 'mm-festival-host';
  var STATE_MAP = new WeakMap();
  var uidCounter = 0;

  function nextId(prefix) {
    uidCounter += 1;
    return 'mmf-' + prefix + '-' + uidCounter;
  }

  function normalizeMode(mode) {
    if (typeof mode !== 'string') {
      return 'off';
    }
    var clean = mode.trim().toLowerCase();
    if (clean === 'christmas' || clean === 'spring') {
      return clean;
    }
    return 'off';
  }

  function cleanupRoot(root) {
    var prev = STATE_MAP.get(root);
    if (prev) {
      if (prev.observer) {
        prev.observer.disconnect();
      }
      if (prev.onResize) {
        global.removeEventListener('resize', prev.onResize);
      }
      if (prev.rafId && global.cancelAnimationFrame) {
        global.cancelAnimationFrame(prev.rafId);
      }
      STATE_MAP.delete(root);
    }

    var existing = root.querySelectorAll('.' + LAYER_CLASS);
    for (var i = 0; i < existing.length; i += 1) {
      if (existing[i].parentNode === root) {
        root.removeChild(existing[i]);
      }
    }

    root.classList.remove(HOST_CLASS);
    root.removeAttribute('data-mm-festival');
  }

  /* Measure true left/right breathing room outside the input box */
  function measureSideSpace(root) {
    var rect = root.getBoundingClientRect();
    if (!rect || rect.width < 10) {
      return null;
    }

    var vw = global.innerWidth || (document.documentElement && document.documentElement.clientWidth) || 0;
    var leftGap = rect.left;
    var rightGap = vw > 0 ? vw - rect.right : Infinity;

    var node = root.parentElement;
    var hops = 0;
    while (node && node !== document.body && node !== document.documentElement && hops < 8) {
      var pr = node.getBoundingClientRect();
      if (pr && pr.width > rect.width + 18) {
        leftGap = Math.min(leftGap, rect.left - pr.left);
        rightGap = Math.min(rightGap, pr.right - rect.right);
        break;
      }
      node = node.parentElement;
      hops += 1;
    }

    return Math.min(leftGap, rightGap);
  }

  function applySpaceTier(root, layer) {
    var gap = measureSideSpace(root);
    if (gap === null) {
      return;
    }
    var tier = 'wide';
    if (gap < 20) {
      tier = 'tight';
    } else if (gap < 52) {
      tier = 'narrow';
    }
    if (layer.getAttribute('data-mm-festival-space') !== tier) {
      layer.setAttribute('data-mm-festival-space', tier);
    }
  }

  function watchLayout(root, layer) {
    var state = { observer: null, onResize: null, rafId: 0 };

    function schedule() {
      if (state.rafId) {
        return;
      }
      if (global.requestAnimationFrame) {
        state.rafId = global.requestAnimationFrame(function () {
          state.rafId = 0;
          applySpaceTier(root, layer);
        });
      } else {
        applySpaceTier(root, layer);
      }
    }

    applySpaceTier(root, layer);

    state.onResize = schedule;
    global.addEventListener('resize', state.onResize, { passive: true });

    if (typeof global.ResizeObserver === 'function') {
      var observer = new global.ResizeObserver(schedule);
      observer.observe(root);
      if (root.parentElement) {
        observer.observe(root.parentElement);
      }
      state.observer = observer;
    }

    return state;
  }

  function snowflakeSvg(detailed) {
    if (detailed) {
      return (
        '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.15" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
          '<path d="M8 1.4v13.2M2.3 4.7l11.4 6.6M13.7 4.7L2.3 11.3"/>' +
          '<path d="M6.4 3.1L8 4.6l1.6-1.5M6.4 12.9L8 11.4l1.6 1.5"/>' +
          '<path d="M3.1 6.7l1.9-.3-.5-1.9M12.9 9.3l-1.9.3.5 1.9"/>' +
          '<path d="M12.9 6.7l-1.9-.3.5-1.9M3.1 9.3l1.9.3-.5 1.9"/>' +
        '</svg>'
      );
    }
    return (
      '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.1" stroke-linecap="round" aria-hidden="true">' +
        '<path d="M6 1.2v9.6M1.8 3.6l8.4 4.8M10.2 3.6L1.8 8.4"/>' +
        '<circle cx="6" cy="6" r="1.1" fill="currentColor" stroke="none"/>' +
      '</svg>'
    );
  }

  // The first layer links the three drifts into one uneven snow line.
  // Fixed coordinates avoid jumps on re-mount and window resize.
  function snowEdge() {
    var d='M15 23'
    for(var x=21;x<740;x+=4){
      var y=19.3+Math.sin(x*.061)*1.05+Math.sin(x*.22)*.85+Math.cos(x*1.42)*.6
      d+=' Q'+(x-2)+' '+(y-1.1).toFixed(1)+' '+x+' '+y.toFixed(1)
    }
    return '<path d="'+d+' L746 24 Q660 26 540 24 T344 24 Q208 27 15 23Z" fill="var(--mm-festival-snow-mid)"/>'
  }

  function buildChristmasMarkup() {
    var id = nextId('xmas');
    var gBody = id + '-body';
    var gBodySoft = id + '-body-soft';
    var gShade = id + '-shade';
    var gShadow = id + '-shadow';
    var fBlur = id + '-blur';
    var fDeep = id + '-deep';

    return (
      '<div class="mm-festival-christmas-rim"></div>' +
      '<div class="mm-festival-snow-wrap">' +
        '<svg class="mm-festival-snow-svg" viewBox="0 0 760 44" preserveAspectRatio="none" aria-hidden="true">' +
          '<defs>' +
            '<linearGradient id="' + gBody + '" x1="0" y1="0" x2="0" y2="1">' +
              '<stop offset="0%" style="stop-color:var(--mm-festival-snow-top)"/>' +
              '<stop offset="58%" style="stop-color:var(--mm-festival-snow-mid)"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-snow-shade)"/>' +
            '</linearGradient>' +
            '<linearGradient id="' + gBodySoft + '" x1="0" y1="0" x2="0" y2="1">' +
              '<stop offset="0%" style="stop-color:var(--mm-festival-snow-top)" stop-opacity="0.98"/>' +
              '<stop offset="72%" style="stop-color:var(--mm-festival-snow-mid)" stop-opacity="0.96"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-snow-lip)" stop-opacity="0.92"/>' +
            '</linearGradient>' +
            '<linearGradient id="' + gShade + '" x1="0" y1="0" x2="0" y2="1">' +
              '<stop offset="0%" style="stop-color:var(--mm-festival-snow-shade)" stop-opacity="0"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-snow-lip)" stop-opacity="0.72"/>' +
            '</linearGradient>' +
            '<linearGradient id="' + gShadow + '" x1="0" y1="0" x2="0" y2="1">' +
              '<stop offset="0%" style="stop-color:var(--mm-festival-snow-shadow-deep)" stop-opacity="0.9"/>' +
              '<stop offset="46%" style="stop-color:var(--mm-festival-snow-shadow)" stop-opacity="0.65"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-snow-shadow)" stop-opacity="0"/>' +
            '</linearGradient>' +
            '<filter id="' + fBlur + '" x="-4%" y="-40%" width="108%" height="200%">' +
              '<feGaussianBlur stdDeviation="2.6"/>' +
            '</filter>' +
            '<filter id="' + fDeep + '" x="-3%" y="-30%" width="106%" height="180%">' +
              '<feGaussianBlur stdDeviation="1.15"/>' +
            '</filter>' +
          '</defs>' +

          /* Soft ambient ice-blue cast shadow under snowdrifts */
          '<g filter="url(#' + fBlur + ')">' +
            '<path d="M12 24.5 C24 22.8,56 22.4,98 22.5 C144 22.6,192 22.8,242 23.6 C228 31.2,188 34.4,142 33.4 C96 34.8,44 33.6,12 27.6 Z" fill="url(#' + gShadow + ')"/>' +
            '<path d="M304 23.2 C338 22.6,416 22.4,454 23.4 C438 29.8,396 31.6,372 30.8 C344 31.5,318 29.2,304 23.2 Z" fill="url(#' + gShadow + ')" opacity="0.82"/>' +
            '<path d="M518 23.6 C562 22.6,628 22.4,678 22.6 C714 22.8,738 24.2,749 27.4 C724 34.2,670 35.4,622 33.8 C578 34.6,536 31.2,518 23.6 Z" fill="url(#' + gShadow + ')"/>' +
          '</g>' +

          /* Crisp contact shadow directly along the overhanging snow lip */
          '<g filter="url(#' + fDeep + ')" opacity="0.72">' +
            '<path d="M15 24.8 C38 24.5,68 29.2,94 27.8 C118 26.5,140 29.8,168 27.8 C196 25.8,218 26.6,238 23.8 L238 26.2 C214 29.4,192 28.4,167 30.2 C138 32.0,118 28.8,93 30.2 C66 31.5,38 27.2,15 26.6 Z" fill="var(--mm-festival-snow-shadow-deep)"/>' +
            '<path d="M311 23.8 C338 26.8,366 25.4,394 26.8 C418 28.0,434 25.6,447 23.6 L447 25.4 C432 27.6,416 29.8,392 28.6 C364 27.2,338 28.6,311 25.4 Z" fill="var(--mm-festival-snow-shadow-deep)" opacity="0.85"/>' +
            '<path d="M522 23.8 C544 26.8,568 25.6,594 28.0 C622 30.4,648 27.2,676 28.6 C704 29.8,728 26.2,746 26.8 L746 28.4 C726 28.2,702 32.0,674 30.6 C646 29.2,620 32.4,592 30.0 C566 27.6,544 28.6,522 25.6 Z" fill="var(--mm-festival-snow-shadow-deep)"/>' +
          '</g>' +

          snowEdge() +
          /* Sculpted left snow bank (hugs 22px corner arc cleanly) */
          '<path d="M11 25.2 C15 21.0,22 17.8,33 16.4 C46 14.8,56 10.6,76 10.8 C95 11.0,108 14.8,125 14.6 C141 14.4,151 11.8,169 12.6 C188 13.4,199 17.2,217 18.8 C227 19.7,236 20.6,243 22.8 C226 25.2,208 24.4,192 26.2 C175 28.1,158 28.8,139 26.8 C122 25.0,108 28.2,89 28.0 C67 27.8,48 24.6,29 25.6 C21 26.0,14 26.8,11 25.2 Z" fill="url(#' + gBody + ')"/>' +
          '<path d="M16 24.2 C35 23.0,55 24.0,76 24.6 C99 25.2,118 22.8,138 23.8 C160 25.0,180 25.2,201 23.6 C217 22.4,228 23.2,238 22.4 C223 24.9,206 24.5,191 26.1 C174 28.0,157 28.7,138 26.7 C121 25.0,107 28.2,88 28.0 C67 27.8,48 24.6,29 25.6 C22 25.9,17 26.0,16 24.2 Z" fill="url(#' + gShade + ')"/>' +
          '<path d="M47 15.2 C58 12.2,72 11.8,87 12.8 M141 15.4 C153 13.0,168 13.0,181 14.8" fill="none" stroke="#ffffff" stroke-width="1.2" stroke-linecap="round" opacity="0.92"/>' +


          /* Airy center snow cushion */
          '<path d="M306 22.8 C319 19.6,333 17.8,348 18.2 C364 18.6,374 15.2,394 15.4 C412 15.6,421 18.6,435 19.4 C443 19.9,449 20.8,454 22.6 C438 24.8,424 25.6,406 24.6 C390 23.8,376 26.4,356 25.8 C338 25.2,320 25.0,306 22.8 Z" fill="url(#' + gBody + ')"/>' +
          '<path d="M312 22.6 C332 23.2,350 23.6,370 23.0 C392 22.2,412 23.4,447 22.2 C433 24.6,420 25.5,405 24.5 C389 23.7,375 26.3,355 25.7 C337 25.1,322 24.8,312 22.6 Z" fill="url(#' + gShade + ')"/>' +
          '<path d="M372 17.2 C384 16.0,398 16.2,410 17.8" fill="none" stroke="#ffffff" stroke-width="1.05" stroke-linecap="round" opacity="0.9"/>' +


          /* Sculpted right snow bank (asymmetric twin, hugs right 22px arc) */
          '<path d="M518 22.6 C528 19.4,540 17.8,554 17.4 C570 17.0,582 12.6,603 12.6 C622 12.6,635 15.6,650 15.0 C667 14.4,678 10.2,699 10.6 C717 11.0,729 14.8,738 18.0 C744 20.2,748 22.8,750 25.8 C743 27.2,732 25.6,721 26.2 C704 27.2,686 29.0,664 27.2 C645 25.6,630 28.4,610 28.2 C587 28.0,570 25.0,550 25.6 C537 26.0,524 24.8,518 22.6 Z" fill="url(#' + gBody + ')"/>' +
          '<path d="M523 22.4 C544 22.8,563 23.0,586 24.2 C606 25.2,626 23.6,646 24.0 C668 24.6,688 25.0,710 23.6 C724 22.8,736 23.4,746 24.6 C738 26.8,728 25.6,719 26.1 C702 27.2,685 28.9,663 27.1 C644 25.5,629 28.3,609 28.1 C586 27.9,569 24.9,549 25.5 C537 25.9,528 24.6,523 22.4 Z" fill="url(#' + gShade + ')"/>' +
          '<path d="M582 14.8 C594 13.4,608 13.4,622 14.8 M675 13.0 C689 11.4,705 11.6,719 13.8" fill="none" stroke="#ffffff" stroke-width="1.2" stroke-linecap="round" opacity="0.92"/>' +

          /* Crisp micro ice-glints resting on the snow */
          '<path d="M112 10.6 l0.9 2.2 l2.2 0.9 l-2.2 0.9 l-0.9 2.2 l-0.9 -2.2 l-2.2 -0.9 l2.2 -0.9 Z" fill="#ffffff" opacity="0.88"/>' +
          '<path d="M648 11.6 l0.8 1.9 l1.9 0.8 l-1.9 0.8 l-0.8 1.9 l-0.8 -1.9 l-1.9 -0.8 l1.9 -0.8 Z" fill="#ffffff" opacity="0.85"/>' +
          '<path d="M362 13.8 l0.6 1.4 l1.4 0.6 l-1.4 0.6 l-0.6 1.4 l-0.6 -1.4 l-1.4 -0.6 l1.4 -0.6 Z" fill="var(--mm-festival-flake-fill)" opacity="0.65"/>' +
        '</svg>' +
      '</div>' +

      '<svg class="mm-festival-holly" viewBox="0 0 40 22" aria-hidden="true">' +
        '<path d="M20 16Q12 19 9 15L8 13L2 12L4 9L1 5L7 6L10 3L13 7L17 7Z" fill="#07815a"/>' +
        '<path d="M18 16L22 7L26 8L30 2L32 5L38 3L37 8L39 11L34 12L33 16L26 14Z" fill="#0aae71"/>' +
        '<path d="M6 8L18 15L34 7" fill="none" stroke="#9cf0c8" stroke-width=".75"/>' +
        '<circle cx="15" cy="16" r="3.4" fill="#be2736"/><circle cx="22" cy="16" r="3.6" fill="#e44b32"/><circle cx="19" cy="11" r="3" fill="#f96b40"/>' +
        '<path d="M18 10h1m1 5h1m-8 0h1" stroke="#ffe6b0" stroke-linecap="round"/>' +
      '</svg>' +
      /* Subtle Megmeet green micro fairy lights */
      '<div class="mm-festival-lights" aria-hidden="true">' +
        '<span class="mm-festival-light mm-festival-light--1"></span>' +
        '<span class="mm-festival-light mm-festival-light--2"></span>' +
        '<span class="mm-festival-light mm-festival-light--3"></span>' +
        '<span class="mm-festival-light mm-festival-light--4"></span>' +
        '<span class="mm-festival-light mm-festival-light--5"></span>' +
        '<span class="mm-festival-light mm-festival-light--6"></span>' +
        '<span class="mm-festival-light mm-festival-light--7"></span>' +
      '</div>' +

      /* Tiny snowflakes softly falling along the upper edge band only */
      '<div class="mm-festival-flakes" aria-hidden="true">' +
        '<span class="mm-festival-flake mm-festival-flake--1">' + snowflakeSvg(true) + '</span>' +
        '<span class="mm-festival-flake mm-festival-flake--dot mm-festival-flake--2"></span>' +
        '<span class="mm-festival-flake mm-festival-flake--3">' + snowflakeSvg(false) + '</span>' +
        '<span class="mm-festival-flake mm-festival-flake--dot mm-festival-flake--4"></span>' +
        '<span class="mm-festival-flake mm-festival-flake--5">' + snowflakeSvg(true) + '</span>' +
        '<span class="mm-festival-flake mm-festival-flake--dot mm-festival-flake--6"></span>' +
        '<span class="mm-festival-flake mm-festival-flake--7">' + snowflakeSvg(false) + '</span>' +
        '<span class="mm-festival-flake mm-festival-flake--dot mm-festival-flake--8"></span>' +
        '<span class="mm-festival-flake mm-festival-flake--9">' + snowflakeSvg(true) + '</span>' +
        '<span class="mm-festival-flake mm-festival-flake--dot mm-festival-flake--10"></span>' +
      '</div>'
    );
  }

  function buildFirecrackerUnit(cx, cy, angleDeg, len, gRed, gGold) {
    var half = len / 2;
    return (
      '<g transform="translate(' + cx + ' ' + cy + ') rotate(' + angleDeg + ')">' +
        /* Glossy cylindrical crimson body */
        '<rect x="' + (-half) + '" y="-2.9" width="' + len + '" height="5.8" rx="1.2" fill="url(#' + gRed + ')"/>' +
        /* Brushed antique-gold collar bands */
        '<rect x="' + (-half + 1.1) + '" y="-2.9" width="1.7" height="5.8" fill="url(#' + gGold + ')"/>' +
        '<rect x="' + (half - 2.8) + '" y="-2.9" width="1.7" height="5.8" fill="url(#' + gGold + ')"/>' +
        /* Subtle center paper gold pinstripe */
        '<rect x="-0.45" y="-2.9" width="0.9" height="5.8" fill="url(#' + gGold + ')" opacity="0.68"/>' +
        /* Specular highlight streak */
        '<rect x="' + (-half + 1.6) + '" y="-1.75" width="' + (len - 3.2) + '" height="0.85" rx="0.4" fill="#ffd8c2" opacity="0.42"/>' +
        /* Recessed crimp end */
        '<ellipse cx="' + (half) + '" cy="0" rx="0.7" ry="2.55" fill="#4f0a0a"/>' +
      '</g>'
    );
  }

  function buildCoupletSvg(idPrefix) {
    var gPaper = idPrefix + '-paper';
    var gRod = idPrefix + '-rod';
    var gGold = idPrefix + '-gold';
    var gSheen = idPrefix + '-sheen';

    return (
      '<svg class="mm-festival-couplet-svg" viewBox="0 0 38 135" preserveAspectRatio="none" aria-hidden="true">' +
        '<defs>' +
          '<linearGradient id="' + gPaper + '" x1="0" y1="0" x2="1" y2="1">' +
            '<stop offset="0%" style="stop-color:var(--mm-festival-red-top)"/>' +
            '<stop offset="52%" style="stop-color:var(--mm-festival-red-mid)"/>' +
            '<stop offset="100%" style="stop-color:var(--mm-festival-red-deep)"/>' +
          '</linearGradient>' +
          '<linearGradient id="' + gRod + '" x1="0" y1="0" x2="0" y2="1">' +
            '<stop offset="0%" style="stop-color:var(--mm-festival-gold-hi)"/>' +
            '<stop offset="50%" style="stop-color:var(--mm-festival-gold-mid)"/>' +
            '<stop offset="100%" style="stop-color:var(--mm-festival-gold-deep)"/>' +
          '</linearGradient>' +
          '<linearGradient id="' + gGold + '" x1="0" y1="0" x2="1" y2="1">' +
            '<stop offset="0%" style="stop-color:var(--mm-festival-gold-hi)"/>' +
            '<stop offset="100%" style="stop-color:var(--mm-festival-gold-mid)"/>' +
          '</linearGradient>' +
          '<linearGradient id="' + gSheen + '" x1="0" y1="0" x2="1" y2="0">' +
            '<stop offset="0%" stop-color="#ffffff" stop-opacity="0"/>' +
            '<stop offset="32%" stop-color="#ffe7c2" stop-opacity="0.12"/>' +
            '<stop offset="68%" stop-color="#ffffff" stop-opacity="0"/>' +
          '</linearGradient>' +
        '</defs>' +

        /* Top gold hanging cord */
        '<path d="M13 7 L19 1.6 L25 7" fill="none" stroke="url(#' + gGold + ')" stroke-width="0.95" stroke-linecap="round"/>' +
        '<circle cx="19" cy="1.8" r="1.2" fill="url(#' + gRod + ')"/>' +

        /* Scroll crimson silk-paper body */
        '<rect x="3" y="8" width="32" height="113" rx="1.6" fill="url(#' + gPaper + ')"/>' +
        '<rect x="3" y="8" width="32" height="113" rx="1.6" fill="url(#' + gSheen + ')"/>' +

        /* Double hairline antique-gold frame */
        '<rect x="5.4" y="11.2" width="27.2" height="106.6" rx="0.8" fill="none" stroke="url(#' + gGold + ')" stroke-width="0.75" opacity="0.86"/>' +
        '<rect x="7.1" y="12.9" width="23.8" height="103.2" rx="0.4" fill="none" stroke="url(#' + gGold + ')" stroke-width="0.35" opacity="0.46"/>' +

        /* Delicate key-fret corner ornaments */
        '<path d="M5.4 16.5 h3.8 v-2.2 h-1.7 v1.1 M32.6 16.5 h-3.8 v-2.2 h1.7 v1.1 M5.4 112.5 h3.8 v2.2 h-1.7 v-1.1 M32.6 112.5 h-3.8 v2.2 h1.7 v-1.1" fill="none" stroke="url(#' + gGold + ')" stroke-width="0.65" opacity="0.82"/>' +

        /* Subtle gold-fleck xuan paper specks */
        '<g fill="var(--mm-festival-gold-hi)" opacity="0.34">' +
          '<rect x="8.8" y="21" width="1.1" height="1.1" transform="rotate(24 9.3 21.5)"/>' +
          '<circle cx="28.4" cy="31" r="0.65"/>' +
          '<rect x="26.5" y="47" width="1.0" height="1.0" transform="rotate(40 27 47.5)"/>' +
          '<circle cx="9.2" cy="59" r="0.7"/>' +
          '<circle cx="29.0" cy="76" r="0.6"/>' +
          '<rect x="8.4" y="88" width="1.1" height="1.1" transform="rotate(18 9 88.5)"/>' +
          '<circle cx="27.2" cy="102" r="0.72"/>' +
          '<rect x="10.6" y="109" width="0.9" height="0.9" transform="rotate(32 11 109.5)"/>' +
        '</g>' +

        /* Top & bottom brushed antique-gold scroll rods with end finials */
        '<rect x="0.8" y="6.8" width="36.4" height="3.2" rx="1.6" fill="url(#' + gRod + ')"/>' +
        '<rect x="0.4" y="6.4" width="2.4" height="4.0" rx="1.1" fill="url(#' + gRod + ')"/>' +
        '<rect x="35.2" y="6.4" width="2.4" height="4.0" rx="1.1" fill="url(#' + gRod + ')"/>' +

        '<rect x="0.8" y="119" width="36.4" height="3.2" rx="1.6" fill="url(#' + gRod + ')"/>' +
        '<rect x="0.4" y="118.6" width="2.4" height="4.0" rx="1.1" fill="url(#' + gRod + ')"/>' +
        '<rect x="35.2" y="118.6" width="2.4" height="4.0" rx="1.1" fill="url(#' + gRod + ')"/>' +

        /* Delicate miniature silk tassel below bottom roller */
        '<g class="mm-festival-tassel-sway">' +
          '<line x1="19" y1="122.2" x2="19" y2="125.2" stroke="url(#' + gGold + ')" stroke-width="0.95"/>' +
          '<circle cx="19" cy="126.0" r="1.4" fill="url(#' + gRod + ')"/>' +
          '<path d="M17.5 127.0 L16.9 133.2 L19 134.2 L21.1 133.2 L20.5 127.0 Z" fill="url(#' + gPaper + ')"/>' +
          '<path d="M18.4 127.4 v6.0 M19.6 127.4 v6.0" stroke="url(#' + gGold + ')" stroke-width="0.35" opacity="0.65"/>' +
        '</g>' +
      '</svg>'
    );
  }

  function buildCoupletChars(chars) {
    var html = '<div class="mm-festival-couplet-chars">';
    for (var i = 0; i < chars.length; i += 1) {
      html += '<span>' + chars[i] + '</span>';
    }
    html += '</div>';
    return html;
  }

  function buildSpringMarkup() {
    var id = nextId('spr');
    var gRed = id + '-red';
    var gGold = id + '-gold';
    var gKnot = id + '-knot';
    var gSpark = id + '-spark';

    /* 7 mini interlaced firecrackers echoing MEGMEET */
    var crackers =
      buildFirecrackerUnit(26, 13.4, -27, 13.2, gRed, gGold) +
      buildFirecrackerUnit(36.5, 16.0, 29, 13.0, gRed, gGold) +
      buildFirecrackerUnit(48.5, 12.6, -24, 13.2, gRed, gGold) +
      buildFirecrackerUnit(60.0, 15.8, 28, 13.2, gRed, gGold) +
      buildFirecrackerUnit(72.0, 12.8, -26, 13.0, gRed, gGold) +
      buildFirecrackerUnit(83.5, 15.6, 26, 13.0, gRed, gGold) +
      buildFirecrackerUnit(95.0, 13.2, -22, 12.8, gRed, gGold);

    return (
      '<div class="mm-festival-spring-rim"></div>' +

      /* Quiet left-shoulder gold-crimson silk button knot for balance */
      '<div class="mm-festival-corner-knot" aria-hidden="true">' +
        '<svg viewBox="0 0 34 15" aria-hidden="true">' +
          '<defs>' +
            '<linearGradient id="' + gKnot + '" x1="0" y1="0" x2="1" y2="1">' +
              '<stop offset="0%" style="stop-color:var(--mm-festival-red-bright)"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-red-deep)"/>' +
            '</linearGradient>' +
          '</defs>' +
          '<path d="M2 8.2 Q10 6.8 17 7.6 Q24 8.4 32 7.2" fill="none" stroke="var(--mm-festival-gold-mid)" stroke-width="1.05" stroke-linecap="round" opacity="0.88"/>' +
          '<path d="M17 3.2 L21.4 7.6 L17 12.0 L12.6 7.6 Z" fill="url(#' + gKnot + ')" stroke="var(--mm-festival-gold-hi)" stroke-width="0.7"/>' +
          '<path d="M17 5.2 L19.4 7.6 L17 10.0 L14.6 7.6 Z" fill="none" stroke="var(--mm-festival-gold-hi)" stroke-width="0.55" opacity="0.9"/>' +
          '<circle cx="17" cy="7.6" r="1.15" fill="var(--mm-festival-gold-hi)"/>' +
        '</svg>' +
      '</div>' +

      /* Top-right original mini red-gold firecracker string */
      '<div class="mm-festival-crackers" aria-hidden="true">' +
        '<svg class="mm-festival-crackers-svg" viewBox="0 0 132 30" aria-hidden="true">' +
          '<defs>' +
            '<linearGradient id="' + gRed + '" x1="0" y1="0" x2="0" y2="1">' +
              '<stop offset="0%" style="stop-color:var(--mm-festival-red-deep)"/>' +
              '<stop offset="28%" style="stop-color:var(--mm-festival-red-bright)"/>' +
              '<stop offset="56%" style="stop-color:var(--mm-festival-red-top)"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-red-deep)"/>' +
            '</linearGradient>' +
            '<linearGradient id="' + gGold + '" x1="0" y1="0" x2="0" y2="1">' +
              '<stop offset="0%" style="stop-color:var(--mm-festival-gold-hi)"/>' +
              '<stop offset="55%" style="stop-color:var(--mm-festival-gold-mid)"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-gold-deep)"/>' +
            '</linearGradient>' +
            '<radialGradient id="' + gSpark + '" cx="50%" cy="50%" r="50%">' +
              '<stop offset="0%" stop-color="#fff9db" stop-opacity="1"/>' +
              '<stop offset="42%" style="stop-color:var(--mm-festival-spark-core)" stop-opacity="0.88"/>' +
              '<stop offset="100%" style="stop-color:var(--mm-festival-spark-tip)" stop-opacity="0"/>' +
            '</radialGradient>' +
          '</defs>' +

          /* Grounding warm shadow hugging the bezel */
          '<ellipse cx="62" cy="21.4" rx="46" ry="3.2" fill="var(--mm-festival-cracker-shadow)" opacity="0.52"/>' +

          /* Tiny crimson-gold end knot & short tassel hanging cleanly beneath diamond knot */
          '<g class="mm-festival-tassel-sway">' +
            '<circle cx="10.2" cy="18.2" r="1.25" fill="url(#' + gGold + ')"/>' +
            '<path d="M9.0 19.0 L8.3 25.6 L10.2 26.4 L12.1 25.6 L11.4 19.0 Z" fill="url(#' + gRed + ')"/>' +
          '</g>' +

          /* Braided crimson-gold backbone cord */
          '<path d="M10.5 13.6 Q24 10.6 38 14.0 T68 13.8 T102 13.4 Q112 13.0 119.5 14.2" fill="none" stroke="var(--mm-festival-red-deep)" stroke-width="2.1" stroke-linecap="round"/>' +
          '<path d="M10.5 13.6 Q24 10.6 38 14.0 T68 13.8 T102 13.4 Q112 13.0 119.5 14.2" fill="none" stroke="url(#' + gGold + ')" stroke-width="0.95" stroke-dasharray="3.2 2.1" stroke-linecap="round"/>' +

          /* Left diamond knot ring */
          '<path d="M10.2 9.4 L14.4 13.6 L10.2 17.8 L6.0 13.6 Z" fill="url(#' + gRed + ')" stroke="url(#' + gGold + ')" stroke-width="0.8"/>' +
          '<circle cx="10.2" cy="13.6" r="1.25" fill="var(--mm-festival-gold-hi)"/>' +

          /* 7 interlaced mini firecrackers */
          crackers +

          /* Active fuse tip glow */
          '<g class="mm-festival-ember-glow">' +
            '<circle cx="120.2" cy="14.2" r="5.4" fill="url(#' + gSpark + ')"/>' +
            '<circle cx="120.2" cy="14.2" r="1.65" fill="#fff9db"/>' +
          '</g>' +
        '</svg>' +
      '</div>' +

      /* Subtle rising golden-vermilion micro-sparks near fuse tip */
      '<div class="mm-festival-sparks" aria-hidden="true">' +
        '<span class="mm-festival-spark mm-festival-spark--1"></span>' +
        '<span class="mm-festival-spark mm-festival-spark--dash mm-festival-spark--2"></span>' +
        '<span class="mm-festival-spark mm-festival-spark--3"></span>' +
        '<span class="mm-festival-spark mm-festival-spark--4"></span>' +
        '<span class="mm-festival-spark mm-festival-spark--dash mm-festival-spark--5"></span>' +
        '<span class="mm-festival-spark mm-festival-spark--6"></span>' +
        '<span class="mm-festival-spark mm-festival-spark--7"></span>' +
      '</div>' +

      /* Outer left mini couplet (下联, no banner) */
      '<div class="mm-festival-couplet mm-festival-couplet--left" aria-hidden="true">' +
        '<div class="mm-festival-couplet-inner">' +
          buildCoupletSvg(id + '-cl') +
          buildCoupletChars(['智', '助', '丰', '年']) +
        '</div>' +
      '</div>' +

      /* Outer right mini couplet (上联, no banner) */
      '<div class="mm-festival-couplet mm-festival-couplet--right" aria-hidden="true">' +
        '<div class="mm-festival-couplet-inner">' +
          buildCoupletSvg(id + '-cr') +
          buildCoupletChars(['岁', '启', '新', '象']) +
        '</div>' +
      '</div>'
    );
  }

  function renderFestival(root, mode) {
    if (!root || root.nodeType !== 1) {
      return;
    }

    cleanupRoot(root);

    var resolved = normalizeMode(mode);
    if (resolved === 'off') {
      return;
    }

    root.classList.add(HOST_CLASS);
    root.setAttribute('data-mm-festival', resolved);

    var layer = document.createElement('div');
    layer.className = LAYER_CLASS + ' mm-festival-' + resolved;
    layer.setAttribute('aria-hidden', 'true');
    layer.innerHTML = resolved === 'christmas' ? buildChristmasMarkup() : buildSpringMarkup();

    root.appendChild(layer);

    if (resolved === 'spring') {
      STATE_MAP.set(root, watchLayout(root, layer));
    }
  }

  global.renderFestival = renderFestival;
})(typeof window !== 'undefined' ? window : this);
;
(() => {
  'use strict'

  let chinese
  try {
    const formatter = new Intl.DateTimeFormat('en', {
      calendar: 'chinese', numberingSystem: 'latn', timeZone: 'UTC',
      month: 'numeric', day: 'numeric',
    })
    if (formatter.resolvedOptions().calendar === 'chinese') chinese = formatter
  } catch {
    // A reduced ICU build can still show the Gregorian holidays.
  }

  // HK Observatory Gregorian / lunar conversion tables, 2026–35.
  // https://www.hko.gov.hk/tc/gts/time/conversion.htm
  // ICU 78 puts the first lunar month of 2027 one day late. Resolve just
  // the decorated days locally. Entries use MMDD for Laba, New Year,
  // Dragon Boat, Qixi, Mid-Autumn and Double Ninth. Ignore leap months.
  const holidayDates = {
    2026: [126, 217, 619, 819, 925, 1018],
    2027: [115, 206, 609, 808, 915, 1008],
    2028: [104, 126, 528, 826, 1003, 1026],
    2029: [122, 213, 616, 816, 922, 1016],
    2030: [111, 203, 605, 805, 912, 1005],
    2031: [101, 123, 624, 824, 1001, 1024],
    2032: [120, 211, 612, 812, 919, 1012],
    2033: [108, 131, 601, 801, 908, 1001],
    2034: [127, 219, 620, 820, 927, 1020],
    2035: [116, 208, 610, 810, 916, 1009],
  }
  function holidayKey(year, month, day) {
    const row = holidayDates[year]
    if (row) {
      const start = Date.UTC(year, Math.floor(row[1] / 100) - 1, row[1] % 100)
      const offset = (Date.UTC(year, month - 1, day) - start) / 86400000
      if (offset === -1) return 'eve'
      if (offset >= 0 && offset <= 6) return 101 + offset
      if (offset === 14) return 115
      const index = row.indexOf(month * 100 + day)
      return index < 0 ? null : [1208, 101, 505, 707, 815, 909][index]
    }
    return lunarDay(year, month, day)
  }
  function lunarDay(year, month, day) {
    if (!chinese) return null
    // Copy the local calendar date into UTC. Day overflow then works across DST.
    const parts = chinese.formatToParts(Date.UTC(year, month - 1, day, 12))
    const monthText = parts.find(part => part.type === 'month')?.value
    const dayText = parts.find(part => part.type === 'day')?.value
    // ICU marks leap months with a suffix such as "5bis". Never truncate it.
    if (!/^\d+$/.test(monthText) || !/^\d+$/.test(dayText)) return null
    return Number(monthText) * 100 + Number(dayText)
  }

  function isSpring({ lunar, year, month, day }) {
    if (lunar === 'eve' || (lunar >= 101 && lunar <= 107)) return true
    return (lunar === 1229 || lunar === 1230) && lunarDay(year, month, day + 1) === 101
  }

  function isQingming({ year, month, day }) {
    // Qingming falls on a solar term. This century's day formula uses Beijing dates.
    if (month !== 4 || year < 2000 || year > 2099) return false
    const y = year - 2000
    return day === Math.floor(y * 0.2422 + 4.81) - Math.floor(y / 4)
  }

  function isEaster({ year, month, day }) {
    if (month !== 3 && month !== 4) return false
    // Gregorian computus (Meeus/Jones/Butcher).
    const a = year % 19
    const b = Math.floor(year / 100)
    const c = year % 100
    const f = Math.floor((b + 8) / 25)
    const g = Math.floor((b - f + 1) / 3)
    const h = (19 * a + b - Math.floor(b / 4) - g + 15) % 30
    const l = (32 + 2 * (b % 4) + 2 * Math.floor(c / 4) - h - c % 4) % 7
    const m = Math.floor((a + 11 * h + 22 * l) / 451)
    const n = h + l - 7 * m + 114
    return month === Math.floor(n / 31) && day === n % 31 + 1
  }

  const nthWeekday = (month, weekday, n) => date =>
    date.month === month && date.weekday === weekday && Math.ceil(date.day / 7) === n

  // First match wins. Traditional dates precede civil dates and then world holidays.
  const rules = [
    ['spring', '春节', 'cn', '除夕至正月初七', isSpring],
    ['lantern', '元宵节', 'cn', '正月十五', d => d.lunar === 115],
    ['dragon', '端午节', 'cn', '五月初五（农历）', d => d.lunar === 505],
    ['moon', '中秋节', 'cn', '八月十五（农历）', d => d.lunar === 815],
    ['qixi', '七夕节', 'cn', '七月初七（农历）', d => d.lunar === 707],
    ['chongyang', '重阳节', 'cn', '九月初九（农历）', d => d.lunar === 909],
    ['laba', '腊八节', 'cn', '腊月初八', d => d.lunar === 1208],
    ['qingming', '清明节', 'cn', '清明当日（4月4日或5日）', isQingming],
    ['national', '国庆节', 'cn', '10月1日至3日', d => d.month === 10 && d.day <= 3],
    ['labor', '劳动节', 'cn', '5月1日', d => d.month === 5 && d.day === 1],
    ['children', '儿童节', 'cn', '6月1日', d => d.month === 6 && d.day === 1],
    ['teacher', '教师节', 'cn', '9月10日', d => d.month === 9 && d.day === 10],
    ['christmas', '圣诞节', 'world', '12月24日至26日', d => d.month === 12 && d.day >= 24 && d.day <= 26],
    ['newyear', '元旦', 'world', '12月31日至1月1日', d => (d.month === 12 && d.day === 31) || (d.month === 1 && d.day === 1)],
    ['valentine', '情人节', 'world', '2月14日', d => d.month === 2 && d.day === 14],
    ['easter', '复活节', 'world', '每年3月或4月的周日', isEaster],
    ['halloween', '万圣节', 'world', '10月31日', d => d.month === 10 && d.day === 31],
    ['thanks', '美国感恩节', 'world', '11月第四个周四', nthWeekday(11, 4, 4)],
    ['mother', '母亲节', 'world', '5月第二个周日', nthWeekday(5, 0, 2)],
    ['father', '父亲节', 'world', '6月第三个周日', nthWeekday(6, 0, 3)],
    ['women', '国际妇女节', 'world', '3月8日', d => d.month === 3 && d.day === 8],
  ]

  const list = Object.freeze(rules.map(([id, name, group, when]) => Object.freeze({ id, name, group, when })))

  function today(date = new Date(), region = 'auto') {
    if (!Number.isFinite(date?.getTime?.()) || !['auto', 'cn', 'world'].includes(region)) return 'off'
    const year = date.getFullYear()
    const month = date.getMonth() + 1
    const day = date.getDate()
    const lunar = region === 'world' ? null : holidayKey(year, month, day)
    const local = { year, month, day, weekday: date.getDay(), lunar }
    for (const [id, , group, , matches] of rules) {
      if ((region === 'auto' || group === region) && matches(local)) return id
    }
    return 'off'
  }

  window.megmeetCalendar = Object.freeze({ list, today })
})()
;
(function () {
  window.megmeetOrnaments = {
    lantern:
      '<path d="M22 0.8v2.6" stroke="#d9a441" stroke-width="1.1" stroke-linecap="round"/>' +
      '<path d="M22 3.2c6.5 1.8 18 4.4 26 2.8 11-2.2 21-1.2 31 3.4 5.5 2.5 10.5 3.4 16 1.8" fill="none" stroke="#d9a441" stroke-width="0.7" stroke-dasharray="1.8 2.2" opacity="0.72"/>' +
      '<ellipse cx="22" cy="11.6" rx="9.2" ry="7.4" fill="#d93829" stroke="#f0b64e" stroke-width="0.8"/>' +
      '<ellipse cx="22" cy="11.6" rx="5.6" ry="7.2" fill="#e84b36" stroke="#f2be5c" stroke-width="0.55" opacity="0.92"/>' +
      '<ellipse cx="22" cy="11.6" rx="2.6" ry="7.0" fill="#f78b3b" opacity="0.52"/>' +
      '<ellipse cx="22" cy="11.2" rx="3.4" ry="4.4" fill="#ffe194" opacity="0.48"/>' +
      '<path d="M16.6 5.2c1.2-.8 2.8-1.2 4.2-1.2" fill="none" stroke="#ffd8a8" stroke-width="0.9" stroke-linecap="round" opacity="0.7"/>' +
      '<rect x="17.8" y="3.2" width="8.4" height="2" rx="0.8" fill="#eab34a" stroke="#9a6714" stroke-width="0.45"/>' +
      '<rect x="18.2" y="18" width="7.6" height="1.9" rx="0.7" fill="#eab34a" stroke="#9a6714" stroke-width="0.45"/>' +
      '<path d="M22 19.9v2.2M20.6 22.1l-.8 3.2M22 22.1l.2 3.3M23.4 22.1l1.1 3.1" fill="none" stroke="#e04332" stroke-width="1" stroke-linecap="round"/>' +
      '<circle cx="22" cy="20.8" r="1" fill="#f4c55a"/>' +
      '<path d="M44 6.2v3" stroke="#d9a441" stroke-width="0.8"/>' +
      '<circle cx="44" cy="13.2" r="4.4" fill="#ef7e2f" stroke="#f4c55a" stroke-width="0.65"/>' +
      '<ellipse cx="44" cy="13.2" rx="2.1" ry="4.2" fill="#f9ad4f" opacity="0.65"/>' +
      '<rect x="41.8" y="8.4" width="4.4" height="1.3" rx="0.5" fill="#e6b042"/>' +
      '<rect x="42" y="17" width="4" height="1.2" rx="0.5" fill="#e6b042"/>' +
      '<path d="M44 18.2v3.6" stroke="#e85838" stroke-width="0.9" stroke-linecap="round"/>' +
      '<circle cx="58" cy="11.5" r="1.4" fill="#f5b841" opacity="0.75"/>' +
      '<circle cx="67" cy="6.6" r="1.1" fill="#e85d44" opacity="0.68"/>' +
      '<circle cx="76" cy="15.2" r="1.3" fill="#f7c95c" opacity="0.62"/>' +
      '<circle cx="88" cy="10.4" r="1.6" fill="#f0923b" opacity="0.7"/>' +
      '<path class="gleam" d="M34 5.2l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#ffe082"/>' +
      '<path class="gleam" d="M62.5 14l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#ffbe55"/>' +
      '<path class="gleam" d="M82 6.8l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#ffe8a3"/>' +
      '<circle class="gleam" cx="93.5" cy="16.5" r="1.2" fill="#ffd166"/>',

    dragon:
      '<path d="M27.5 4.2l11 10.2-11.2 6.2z" fill="#1b6b4a" stroke="#124a33" stroke-width="0.6" stroke-linejoin="round"/>' +
      '<path d="M10.5 19.8L22.6 4.4c.7-.9 2-.9 2.7 0l9.6 15.2c.6 1-.1 2.2-1.2 2.2H11.8c-1.1 0-1.9-1.1-1.3-2z" fill="#2f9e66" stroke="#1b6b4a" stroke-width="0.8" stroke-linejoin="round"/>' +
      '<path d="M23.8 4.4l9.8 15.8c.2.4-.1 1-.6 1l-12-.2 2.8-16.6z" fill="#43b579" opacity="0.88"/>' +
      '<path d="M18.2 10.4L14 20.6M23.2 8.2L21.4 20.6M27.4 10.6l3.6 10" fill="none" stroke="#1f7a50" stroke-width="0.6" stroke-linecap="round" opacity="0.65"/>' +
      '<path d="M15.8 12.8l12.2 3.2M29.4 11.4l-13.2 4.6" fill="none" stroke="#e9d29c" stroke-width="1.25" stroke-linecap="round"/>' +
      '<path d="M23.5 14.3c1.8-2.4 4.2-2.6 4.2-.8 0 1.4-2.2 1.8-4.2.8z" fill="none" stroke="#f2dfa8" stroke-width="1" stroke-linecap="round"/>' +
      '<path d="M23.5 14.3c-1.8-2.2-4-2.2-3.8-.5.2 1.3 2 1.5 3.8.5z" fill="none" stroke="#f2dfa8" stroke-width="1" stroke-linecap="round"/>' +
      '<path d="M36 22.2c2.5-6.8 6.8-12.6 14.2-16.8-4.6 5.2-7.8 10.8-9.8 16.8z" fill="#3fa68a" stroke="#22705d" stroke-width="0.6" stroke-linejoin="round"/>' +
      '<path d="M40.5 22c3.2-4.6 7.8-7.4 14.2-8.2-4.8 2.2-8.4 4.8-10.6 8.2z" fill="#63c2a4" opacity="0.82"/>' +
      '<path d="M52 17.8c3.6-2.4 7.2-2.4 10.8 0s7.2 2.4 10.8 0 7.2-2.4 10.8 0c3 2 6.2 2.2 9.4.6" fill="none" stroke="#2d9cdb" stroke-width="1.2" stroke-linecap="round" opacity="0.78"/>' +
      '<path d="M56 21.8c3.4-1.8 6.8-1.8 10.2 0s6.8 1.8 10.2 0 6.8-1.8 10.2 0" fill="none" stroke="#4db6ac" stroke-width="0.95" stroke-linecap="round" opacity="0.68"/>' +
      '<circle cx="67.5" cy="9.4" r="2.2" fill="#d9483b" stroke="#f4c55a" stroke-width="0.65"/>' +
      '<path d="M67.5 11.6v2.8" stroke="#2ea87e" stroke-width="0.85" stroke-linecap="round"/>' +
      '<circle cx="77" cy="7.2" r="1" fill="#eab34a" opacity="0.85"/>' +
      '<path class="gleam" d="M47 4.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#8be8cb"/>' +
      '<path class="gleam" d="M72.5 12.2l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6z" fill="#7dd3fc"/>' +
      '<path class="gleam" d="M88 9.2l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z" fill="#fde08a"/>',

    moon:
      '<circle cx="21" cy="13" r="10.2" fill="#f7c85c" stroke="#d99a26" stroke-width="0.75"/>' +
      '<circle cx="19.5" cy="11.5" r="7.4" fill="#ffe08a" opacity="0.58"/>' +
      '<circle cx="14.5" cy="8.2" r="1.8" fill="#e5ab35" opacity="0.34"/>' +
      '<circle cx="26.5" cy="15.8" r="2.1" fill="#e5ab35" opacity="0.28"/>' +
      '<path d="M22.2 12.8c-.7-3.4-.3-6.6 1-7.4.9-.5 1.6 1.2 1.1 4.6M24.2 12.6c1-3.1 2.4-5.9 3.6-5.7.9.1.7 2.2-.8 5.2" fill="#f8f4ec" stroke="#b9a180" stroke-width="0.7" stroke-linecap="round" stroke-linejoin="round"/>' +
      '<path d="M23.1 10.6c-.1-2 .1-3.6.6-4 .4-.2.6.8.3 2.5" fill="#f2a6b2" opacity="0.8"/>' +
      '<ellipse cx="19.2" cy="17.8" rx="5.2" ry="4" fill="#f8f4ec" stroke="#b9a180" stroke-width="0.7"/>' +
      '<circle cx="24" cy="14.3" r="3" fill="#f8f4ec" stroke="#b9a180" stroke-width="0.7"/>' +
      '<circle cx="13.8" cy="18.2" r="1.5" fill="#f8f4ec" stroke="#b9a180" stroke-width="0.65"/>' +
      '<circle cx="25.2" cy="13.9" r="0.65" fill="#a8556a"/>' +
      '<path d="M26.5 14.9h.8" stroke="#d48c9c" stroke-width="0.7" stroke-linecap="round"/>' +
      '<path d="M35 21.8c9-4.8 19-8.8 31-9.6 11-.7 20-2.6 28-6.4" fill="none" stroke="#8f633e" stroke-width="1.35" stroke-linecap="round"/>' +
      '<path d="M51 15.2c2.4-3.6 6-4.2 7.6-1.8-2.2 2.4-5 3.2-7.6 1.8z" fill="#4f7a4e" stroke="#385937" stroke-width="0.5"/>' +
      '<path d="M72 11.4c2.8-2.8 6.4-2.8 7.8-.2-2.6 2-5.4 2.2-7.8.2z" fill="#5e8d58" stroke="#385937" stroke-width="0.5"/>' +
      '<path d="M62 12.6c1.6 3 4.6 4.4 7 2.8-1.4-2.4-3.8-3.8-7-2.8z" fill="#558250" stroke="#385937" stroke-width="0.5"/>' +
      '<g fill="#f5b82e">' +
        '<circle cx="48" cy="12" r="1.25"/><circle cx="50.5" cy="10.4" r="1.15"/><circle cx="49.2" cy="14" r="1.05"/>' +
        '<circle cx="63.5" cy="8.2" r="1.2"/><circle cx="66.2" cy="9.2" r="1.15"/><circle cx="64.8" cy="10.8" r="1.05"/>' +
        '<circle cx="82.5" cy="9.6" r="1.25"/><circle cx="85" cy="8.2" r="1.05"/><circle cx="83.6" cy="11.4" r="1"/>' +
      '</g>' +
      '<ellipse cx="57" cy="20.4" rx="1.2" ry="0.7" transform="rotate(-24 57 20.4)" fill="#f7c948"/>' +
      '<ellipse cx="77.5" cy="18.2" rx="1.1" ry="0.65" transform="rotate(18 77.5 18.2)" fill="#f7c948"/>' +
      '<path class="gleam" d="M37 6.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#ffe799"/>' +
      '<path class="gleam" d="M74 4.2l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6z" fill="#ffcf5c"/>' +
      '<circle class="gleam" cx="92.5" cy="14.2" r="1.3" fill="#ffe58f"/>',

    qixi:
      '<path d="M4 22.8C22 10.6 46 8.2 72 13.8c9 2 17 2.2 25-1.8" fill="none" stroke="#6d72c3" stroke-width="5" stroke-linecap="round" opacity="0.22"/>' +
      '<path d="M4 22.8C22 10.6 46 8.2 72 13.8c9 2 17 2.2 25-1.8" fill="none" stroke="#8b8fe0" stroke-width="2" stroke-linecap="round" opacity="0.68"/>' +
      '<path d="M6 23.6C24 12.6 48 10.4 73 15.8c8.5 1.8 16.5 1.8 23.5-2" fill="none" stroke="#f0c878" stroke-width="0.9" stroke-dasharray="2 2.8" stroke-linecap="round" opacity="0.88"/>' +
      '<g transform="translate(21 11.4)">' +
        '<path d="M-11 2.2L-4.2-.8c2.6-1 5-.2 6.8 1.2 1.2.9 2.2 1 3.6.6-1 1.4-2.2 2.1-3.8 2.1-2.8 0-5.4-.4-8-.2L-11 2.2z" fill="#313f73" stroke="#7b9ee0" stroke-width="0.55" stroke-linejoin="round"/>' +
        '<path d="M-3.8-.6c-1.8-2.6-4.2-4-6.4-3.8 1.2 2 2.8 3.6 4.6 4.4z" fill="#38bdf8" opacity="0.82"/>' +
        '<ellipse cx="-0.4" cy="1.9" rx="2.7" ry="1.2" fill="#f1f5f9" opacity="0.9"/>' +
        '<path d="M5.4 0.8l2-.3-1.7 1.1z" fill="#f3c669"/>' +
      '</g>' +
      '<g transform="translate(38.5 11) scale(-1 1)">' +
        '<path d="M-11 2.2L-4.2-.8c2.6-1 5-.2 6.8 1.2 1.2.9 2.2 1 3.6.6-1 1.4-2.2 2.1-3.8 2.1-2.8 0-5.4-.4-8-.2L-11 2.2z" fill="#313f73" stroke="#a78bfa" stroke-width="0.55" stroke-linejoin="round"/>' +
        '<path d="M-3.8-.6c-1.8-2.6-4.2-4-6.4-3.8 1.2 2 2.8 3.6 4.6 4.4z" fill="#a78bfa" opacity="0.86"/>' +
        '<ellipse cx="-0.4" cy="1.9" rx="2.7" ry="1.2" fill="#f1f5f9" opacity="0.9"/>' +
        '<path d="M5.4 0.8l2-.3-1.7 1.1z" fill="#f3c669"/>' +
      '</g>' +
      '<path d="M29.8 8.2c-1.2-1.8-3.6-1.2-3.4.8.2 1.4 2.2 2.7 3.4 3.6 1.2-.9 3.2-2.2 3.4-3.6.2-2-2.2-2.6-3.4-.8z" fill="#f472b6" stroke="#fda4af" stroke-width="0.45"/>' +
      '<circle cx="56" cy="9.2" r="1.1" fill="#fde68a" opacity="0.8"/>' +
      '<circle cx="67.5" cy="16.8" r="0.95" fill="#c4b5fd" opacity="0.78"/>' +
      '<circle cx="77" cy="9.8" r="1.2" fill="#fbcfe8" opacity="0.76"/>' +
      '<circle cx="88.5" cy="17.5" r="1.05" fill="#93c5fd" opacity="0.78"/>' +
      '<path class="gleam" d="M29.8 2.4l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde08a"/>' +
      '<path class="gleam" d="M62 4.6l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#bae6fd"/>' +
      '<path class="gleam" d="M84 6.2l.9 2.2 2.2.9-2.2.9-.9 2.2-.9-2.2-2.2-.9 2.2-.9z" fill="#f9a8d4"/>' +
      '<circle class="gleam" cx="94" cy="11.2" r="1.1" fill="#fde68a"/>',

    chongyang:
      '<path d="M23 19.2c4.4 2.8 11.4 3.4 20.6 1.8 10.6-1.8 22.4-2.2 37.4-.4" fill="none" stroke="#6c8747" stroke-width="1.25" stroke-linecap="round"/>' +
      '<path d="M12.5 19.4c-2.6-2.4-2.8-5.4-.6-6.2 1.8-.6 3.8 1.2 4.4 4.2l-3.8 2z" fill="#5e8242" stroke="#3f5b2a" stroke-width="0.5"/>' +
      '<path d="M31.6 19.6c3.2-1.8 6.4-.8 7.2 1.6-2.6 1.6-5.4 1.2-7.2-1.6z" fill="#6f964e" stroke="#3f5b2a" stroke-width="0.5"/>' +
      '<g fill="#d97706" stroke="#b45309" stroke-width="0.35">' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(0 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(36 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(72 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(108 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(144 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(180 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(216 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(252 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(288 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="6.2" rx="1.75" ry="4.5" transform="rotate(324 22.5 12.6)"/>' +
      '</g>' +
      '<g fill="#f59e0b" stroke="#d97706" stroke-width="0.3">' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(18 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(63 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(108 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(153 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(198 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(243 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(288 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="7.4" rx="1.5" ry="3.8" transform="rotate(333 22.5 12.6)"/>' +
      '</g>' +
      '<g fill="#fde047">' +
        '<ellipse cx="22.5" cy="9.4" rx="1.15" ry="2.6" transform="rotate(0 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="9.4" rx="1.15" ry="2.6" transform="rotate(60 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="9.4" rx="1.15" ry="2.6" transform="rotate(120 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="9.4" rx="1.15" ry="2.6" transform="rotate(180 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="9.4" rx="1.15" ry="2.6" transform="rotate(240 22.5 12.6)"/>' +
        '<ellipse cx="22.5" cy="9.4" rx="1.15" ry="2.6" transform="rotate(300 22.5 12.6)"/>' +
      '</g>' +
      '<circle cx="22.5" cy="12.6" r="2.2" fill="#92400e"/>' +
      '<circle cx="22.5" cy="12.6" r="1.2" fill="#fbbf24"/>' +
      '<path d="M40.8 19.6l4.6-6.2" stroke="#6c8747" stroke-width="1.1" stroke-linecap="round"/>' +
      '<ellipse cx="45.8" cy="11.8" rx="3" ry="2.2" transform="rotate(-35 45.8 11.8)" fill="#ea580c"/>' +
      '<ellipse cx="46.2" cy="10.8" rx="2" ry="1.3" transform="rotate(-35 46.2 10.8)" fill="#fbbf24"/>' +
      '<path d="M43 13.8c1.6.4 3.4-.6 4.4-2.2-1.8 1.2-3.4 1.6-4.4 2.2z" fill="#5e8242"/>' +
      '<ellipse cx="60" cy="12.2" rx="3" ry="1.2" transform="rotate(-24 60 12.2)" fill="#f59e0b"/>' +
      '<ellipse cx="72.5" cy="15.4" rx="2.6" ry="1.1" transform="rotate(22 72.5 15.4)" fill="#e86f2c"/>' +
      '<ellipse cx="86" cy="10.6" rx="2.8" ry="1.1" transform="rotate(-18 86 10.6)" fill="#fbbf24"/>' +
      '<path class="gleam" d="M53.5 6.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde08a"/>' +
      '<path class="gleam" d="M79 8.4l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#fdba74"/>' +
      '<circle class="gleam" cx="93" cy="16.4" r="1.2" fill="#fcd34d"/>',

    laba:
      '<path d="M16 9.4c-1.4-2 1-3.4.2-5.4M23.5 8.8c-1.2-2.2 1.2-3.6.3-5.8M30.5 9.6c-1.1-1.8.9-3.1.2-4.8" fill="none" stroke="#9ec5d6" stroke-width="0.95" stroke-linecap="round" opacity="0.72"/>' +
      '<ellipse cx="23.5" cy="12.8" rx="12.2" ry="3.4" fill="#7a4424" stroke="#592f17" stroke-width="0.6"/>' +
      '<ellipse cx="23.5" cy="12.2" rx="10.8" ry="2.6" fill="#9a5c34"/>' +
      '<ellipse cx="18.2" cy="11.6" rx="2.1" ry="1.2" transform="rotate(-12 18.2 11.6)" fill="#c92a2a"/>' +
      '<ellipse cx="27.8" cy="12.2" rx="2" ry="1.15" transform="rotate(14 27.8 12.2)" fill="#b91c1c"/>' +
      '<circle cx="22.8" cy="11.2" r="1.15" fill="#f5e6c4"/>' +
      '<circle cx="25.2" cy="11.6" r="1.05" fill="#f0d9a8"/>' +
      '<circle cx="20.6" cy="12.6" r="0.9" fill="#5c940d"/>' +
      '<circle cx="23.6" cy="12.9" r="0.95" fill="#f59f00"/>' +
      '<circle cx="15.8" cy="12.5" r="0.85" fill="#f5e6c4"/>' +
      '<circle cx="31" cy="11.9" r="0.85" fill="#f59f00"/>' +
      '<path d="M11 13c0 5.8 4.4 9.2 12.5 9.2S36 18.8 36 13c-3.8 1.6-8 2.2-12.5 2.2S14.8 14.6 11 13z" fill="#f3efe6" stroke="#8fa3ae" stroke-width="0.75"/>' +
      '<path d="M11.6 14.5c3.8 1.4 7.8 2 11.9 2s8.1-.6 11.9-2" fill="none" stroke="#c92a2a" stroke-width="0.95" stroke-linecap="round"/>' +
      '<path d="M14.2 17.6c3 1 6.1 1.4 9.3 1.4s6.3-.4 9.3-1.4" fill="none" stroke="#d4a24c" stroke-width="0.7" stroke-dasharray="1.5 1.8" stroke-linecap="round"/>' +
      '<rect x="18.6" y="21.6" width="9.8" height="2" rx="0.8" fill="#e5dfd3" stroke="#8fa3ae" stroke-width="0.6"/>' +
      '<path d="M40.4 17.8L48.6 9.8" stroke="#c88d4b" stroke-width="1.65" stroke-linecap="round"/>' +
      '<ellipse cx="39.8" cy="18.6" rx="3" ry="1.8" transform="rotate(-14 39.8 18.6)" fill="#d69e5c" stroke="#8c5a26" stroke-width="0.5"/>' +
      '<ellipse cx="59" cy="15.2" rx="2.1" ry="1.2" transform="rotate(-22 59 15.2)" fill="#c92a2a"/>' +
      '<circle cx="67.2" cy="11.6" r="1.3" fill="#f3d9a4" stroke="#b58c4d" stroke-width="0.4"/>' +
      '<circle cx="75.4" cy="16.4" r="1.2" fill="#e67700"/>' +
      '<circle cx="83.6" cy="12" r="1.15" fill="#74b816"/>' +
      '<circle cx="91.5" cy="15.8" r="1.25" fill="#c92a2a" opacity="0.82"/>' +
      '<path class="gleam" d="M37 5.2l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#ffe082"/>' +
      '<path class="gleam" d="M62.5 7.4l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6z" fill="#ffd8a8"/>' +
      '<path class="gleam" d="M87.2 7.2l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#ffec99"/>',

    qingming:
      '<path d="M3 5.2C18 4.4 33 6.8 50 12.2" fill="none" stroke="#6f624b" stroke-width="1.45" stroke-linecap="round"/>' +
      '<path d="M13 5.4c-1.8 5.4-1.4 12.2 1.2 18.4" fill="none" stroke="#7ea85a" stroke-width="0.9" stroke-linecap="round"/>' +
      '<path d="M24 6.2c-.8 6.2.4 12.4 3.2 17.6" fill="none" stroke="#7ea85a" stroke-width="0.9" stroke-linecap="round"/>' +
      '<path d="M35.5 8.4c.6 5.2 2.4 10 5.4 14.2" fill="none" stroke="#85b262" stroke-width="0.85" stroke-linecap="round"/>' +
      '<g fill="#69bd7a" stroke="#3f7a4d" stroke-width="0.35">' +
        '<ellipse cx="10.2" cy="10.2" rx="3.4" ry="1.05" transform="rotate(-38 10.2 10.2)"/>' +
        '<ellipse cx="15.2" cy="13.4" rx="3.3" ry="1" transform="rotate(34 15.2 13.4)"/>' +
        '<ellipse cx="10.8" cy="17.4" rx="3.2" ry="0.95" transform="rotate(-30 10.8 17.4)"/>' +
        '<ellipse cx="15.8" cy="21" rx="3" ry="0.9" transform="rotate(42 15.8 21)"/>' +
        '<ellipse cx="21.6" cy="11.6" rx="3.4" ry="1.05" transform="rotate(-35 21.6 11.6)"/>' +
        '<ellipse cx="27.2" cy="15.2" rx="3.2" ry="1" transform="rotate(32 27.2 15.2)"/>' +
        '<ellipse cx="23.4" cy="19.6" rx="3" ry="0.92" transform="rotate(-28 23.4 19.6)"/>' +
        '<ellipse cx="33.8" cy="13.2" rx="3.1" ry="0.95" transform="rotate(-34 33.8 13.2)"/>' +
        '<ellipse cx="39.6" cy="16.8" rx="3" ry="0.92" transform="rotate(36 39.6 16.8)"/>' +
      '</g>' +
      '<g transform="translate(52 10.6)">' +
        '<path d="M-7.2 1.2C-4.6-.8-1.4-1.2 1.8-.2c2.2.7 3.8.5 5.4-.4-1.4 1.6-3.2 2.2-5.2 1.8-1.8-.4-3.6-.3-5 .4l-4.2 1.6 2-2z" fill="#3a506b" stroke="#6c8fae" stroke-width="0.45" stroke-linejoin="round"/>' +
        '<path d="M-1.2-.2C-3.4-3.2-5.8-4.4-7.6-4c1.2 2 2.8 3.6 4.8 4.4z" fill="#4f6d8c"/>' +
        '<ellipse cx="1.8" cy="0.6" rx="1.6" ry="0.7" fill="#e2e8f0" opacity="0.88"/>' +
      '</g>' +
      '<g stroke="#64b5f6" stroke-width="0.85" stroke-linecap="round" opacity="0.72">' +
        '<path d="M66 5.2l-2.6 6.2"/><path d="M75 10.6l-2.8 6.8"/><path d="M84.5 4.8l-2.4 5.8"/><path d="M92.5 11.4l-2.8 6.6"/>' +
      '</g>' +
      '<ellipse cx="70" cy="19.6" rx="2.8" ry="0.95" transform="rotate(24 70 19.6)" fill="#74c686" stroke="#3f7a4d" stroke-width="0.3"/>' +
      '<circle class="gleam" cx="62" cy="16.2" r="1.05" fill="#93c5fd"/>' +
      '<path class="gleam" d="M79 17.6l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6z" fill="#a7f3d0"/>' +
      '<circle class="gleam" cx="89" cy="6.6" r="1.15" fill="#bae6fd"/>',

    national:
      '<g stroke="#f5b82e" stroke-width="1.2" stroke-linecap="round">' +
        '<path d="M28.8 13h6.4"/><path d="M27.7 15.7l4.5 4.5"/><path d="M25 16.8v6.2"/><path d="M22.3 15.7l-4.5 4.5"/>' +
        '<path d="M21.2 13h-6.4"/><path d="M22.3 10.3l-4.5-4.5"/><path d="M25 9.2V3"/><path d="M27.7 10.3l4.5-4.5"/>' +
      '</g>' +
      '<g stroke="#e03131" stroke-width="1.15" stroke-linecap="round">' +
        '<path d="M28.1 14.3l4.1 1.7"/><path d="M26.3 16.1l1.7 4.1"/><path d="M23.7 16.1l-1.7 4.1"/><path d="M21.9 14.3l-4.1 1.7"/>' +
        '<path d="M21.9 11.7l-4.1-1.7"/><path d="M23.7 9.9l-1.7-4.1"/><path d="M26.3 9.9l1.7-4.1"/><path d="M28.1 11.7l4.1-1.7"/>' +
      '</g>' +
      '<g fill="#e63946">' +
        '<circle cx="36.6" cy="13" r="1.15"/><circle cx="33.2" cy="21.2" r="1.1"/><circle cx="25" cy="24.2" r="1.05"/><circle cx="16.8" cy="21.2" r="1.1"/>' +
        '<circle cx="13.4" cy="13" r="1.15"/><circle cx="16.8" cy="4.8" r="1.1"/><circle cx="25" cy="1.8" r="1.05"/><circle cx="33.2" cy="4.8" r="1.1"/>' +
      '</g>' +
      '<path d="M25 10.3l.9 2 2.1.2-1.6 1.4.5 2.1-1.9-1.1-1.9 1.1.5-2.1-1.6-1.4 2.1-.2z" fill="#ffe066" stroke="#d97706" stroke-width="0.35"/>' +
      '<g stroke="#f76707" stroke-width="1" stroke-linecap="round">' +
        '<path d="M53.5 9.2h3.4"/><path d="M47.1 9.2h-3.4"/><path d="M50.3 6V2.6"/><path d="M50.3 12.4v3.4"/>' +
        '<path d="M52.6 6.9l2.4-2.4"/><path d="M48 6.9l-2.4-2.4"/><path d="M52.6 11.5l2.4 2.4"/><path d="M48 11.5l-2.4 2.4"/>' +
      '</g>' +
      '<circle cx="50.3" cy="9.2" r="1.5" fill="#ffd43b"/>' +
      '<path d="M40 23.6c8-5 19-6.6 32-3.4 9 2.2 17 2 24-2.6" fill="none" stroke="#eab34a" stroke-width="0.85" stroke-dasharray="1.8 2.4" stroke-linecap="round" opacity="0.8"/>' +
      '<circle cx="66" cy="14.2" r="1.25" fill="#e03131"/>' +
      '<circle cx="77" cy="9.4" r="1.35" fill="#f59f00"/>' +
      '<circle cx="88.5" cy="14.8" r="1.15" fill="#e63946"/>' +
      '<path class="gleam" d="M61 5.4l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#ffe066"/>' +
      '<path class="gleam" d="M72.5 13.8l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#ffa94d"/>' +
      '<path class="gleam" d="M84 5.8l.9 2.2 2.2.9-2.2.9-.9 2.2-.9-2.2-2.2-.9 2.2-.9z" fill="#ffe066"/>' +
      '<circle class="gleam" cx="94" cy="10.8" r="1.2" fill="#ffc078"/>',

    labor:
      '<circle cx="19" cy="13" r="9" fill="none" stroke="#d99126" stroke-width="2.7" stroke-dasharray="3.1 2.55"/>' +
      '<circle cx="19" cy="13" r="7.4" fill="#f5b841" stroke="#b57614" stroke-width="0.7"/>' +
      '<circle cx="19" cy="13" r="5.4" fill="none" stroke="#ffe599" stroke-width="0.75" opacity="0.78"/>' +
      '<circle cx="19" cy="13" r="3.1" fill="#475569" fill-opacity="0.34" stroke="#9a6412" stroke-width="0.8"/>' +
      '<path d="M13.8 8.2a6.8 6.8 0 0 1 7.6-1.8" fill="none" stroke="#fff3bf" stroke-width="0.9" stroke-linecap="round" opacity="0.8"/>' +
      '<circle cx="34.8" cy="15.8" r="6.4" fill="none" stroke="#1e8a8a" stroke-width="2.1" stroke-dasharray="2.65 2.38"/>' +
      '<circle cx="34.8" cy="15.8" r="5.2" fill="#2cb1a6" stroke="#176d6b" stroke-width="0.65"/>' +
      '<circle cx="34.8" cy="15.8" r="2.2" fill="#334155" fill-opacity="0.34" stroke="#135856" stroke-width="0.7"/>' +
      '<circle cx="48.5" cy="9.2" r="4" fill="none" stroke="#c86b3c" stroke-width="1.5" stroke-dasharray="2.2 1.99"/>' +
      '<circle cx="48.5" cy="9.2" r="3.2" fill="#e08452" stroke="#9e4d24" stroke-width="0.5"/>' +
      '<circle cx="48.5" cy="9.2" r="1.25" fill="#334155" fill-opacity="0.35"/>' +
      '<path d="M56 18.2h37" stroke="#64748b" stroke-width="0.95" stroke-linecap="round" opacity="0.75"/>' +
      '<path d="M58 18.2v-2.4M64 18.2v-1.4M70 18.2v-2.4M76 18.2v-1.4M82 18.2v-2.4M88 18.2v-1.4" stroke="#64748b" stroke-width="0.8" stroke-linecap="round" opacity="0.75"/>' +
      '<path d="M55 12.6C64 6.4 76 5.6 89 9.8" fill="none" stroke="#2cb1a6" stroke-width="0.85" stroke-dasharray="2 2.4" stroke-linecap="round" opacity="0.8"/>' +
      '<path class="gleam" d="M29.4 4.4l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde08a"/>' +
      '<path class="gleam" d="M67 8l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#6ee7b7"/>' +
      '<path class="gleam" d="M84.5 11l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fdba74"/>',

    children:
      '<path d="M13 18.2c.8 2.8 3 4.8 6.4 6.4M24.2 15.8c-.4 3.4-1.8 6.2-4.8 8.8M35.6 18c-3.4 2.4-8.8 4.4-16.2 6.6" fill="none" stroke="#94a3b8" stroke-width="0.8" stroke-linecap="round"/>' +
      '<ellipse cx="13" cy="11.8" rx="4.9" ry="6" fill="#38bdf8" stroke="#0284c7" stroke-width="0.65"/>' +
      '<path d="M10.4 9c.4-1.6 1.4-2.5 2.5-2.6" fill="none" stroke="#e0f2fe" stroke-width="1" stroke-linecap="round"/>' +
      '<path d="M12.2 17.6l.8 1 .8-1z" fill="#0284c7"/>' +
      '<ellipse cx="24.2" cy="9.2" rx="5.3" ry="6.6" fill="#fb7185" stroke="#e11d48" stroke-width="0.65"/>' +
      '<path d="M21.2 6.2c.5-1.8 1.6-2.8 2.8-2.9" fill="none" stroke="#ffe4e6" stroke-width="1.05" stroke-linecap="round"/>' +
      '<path d="M23.4 15.6l.8 1 .8-1z" fill="#e11d48"/>' +
      '<ellipse cx="35.6" cy="11.4" rx="4.8" ry="5.9" fill="#fbbf24" stroke="#d97706" stroke-width="0.65"/>' +
      '<path d="M33.2 8.8c.4-1.5 1.3-2.4 2.3-2.5" fill="none" stroke="#fef3c7" stroke-width="1" stroke-linecap="round"/>' +
      '<path d="M34.8 17.1l.8 1 .8-1z" fill="#d97706"/>' +
      '<path d="M47 18.8c3.6-4.2 6.8-3.8 10.2-.4s6.8 3.2 10.4-1.2" fill="none" stroke="#34d399" stroke-width="1.2" stroke-linecap="round"/>' +
      '<path d="M62 7.6c3.8-2.8 7.6-1.8 10.4 1.6" fill="none" stroke="#a78bfa" stroke-width="1.15" stroke-linecap="round"/>' +
      '<polygon points="75,6 81,7.8 76.5,12.2" fill="#fb7185"/>' +
      '<polygon points="84,12.5 90.2,10.2 88.2,16.4" fill="#38bdf8"/>' +
      '<circle cx="51" cy="7.8" r="1.4" fill="#fbbf24"/>' +
      '<circle cx="67.5" cy="18.2" r="1.25" fill="#fb7185"/>' +
      '<circle cx="92.5" cy="7.6" r="1.35" fill="#34d399"/>' +
      '<path class="gleam" d="M46.5 9.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde047"/>' +
      '<path class="gleam" d="M72.5 12l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#67e8f9"/>' +
      '<path class="gleam" d="M89.2 17.2l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z" fill="#f9a8d4"/>',

    teacher:
      '<path d="M5.5 8.8c4.4-2.2 10.2-2.2 15.8.4 5.6-2.6 11.4-2.6 15.8-.4v13c-4.6-2.1-10.2-2.1-15.8.5-5.6-2.6-11.2-2.6-15.8-.5z" fill="#2c6e8a" stroke="#1e4e63" stroke-width="0.7" stroke-linejoin="round"/>' +
      '<path d="M7.2 7.2c4.1-2 9.4-1.8 14.1.9 4.7-2.7 10-2.9 14.1-.9v12.6c-4.2-1.9-9.4-1.8-14.1.8-4.7-2.6-9.9-2.7-14.1-.8z" fill="#f8f5ee" stroke="#9aa8b4" stroke-width="0.65" stroke-linejoin="round"/>' +
      '<path d="M21.3 8.1v12.5" stroke="#b6c2cc" stroke-width="0.8"/>' +
      '<path d="M10.4 10.8c2.6-.7 5.2-.6 7.8.4M10.4 13.8c2.6-.7 5.2-.6 7.8.4M10.4 16.8c2.2-.6 4.4-.5 6.6.2" fill="none" stroke="#94a3b8" stroke-width="0.7" stroke-linecap="round"/>' +
      '<path d="M24.6 10.8c2.6-.7 5.2-.6 7.8.4M24.6 13.8c2.6-.7 5.2-.6 7.8.4" fill="none" stroke="#94a3b8" stroke-width="0.7" stroke-linecap="round"/>' +
      '<path d="M26.2 18.8v5.4l1.5-1.1 1.5 1.1v-5.4z" fill="#e04f43"/>' +
      '<g transform="translate(42 12.6) rotate(-32)">' +
        '<rect x="-11" y="-2.2" width="16.5" height="4.4" rx="0.5" fill="#f5b82e" stroke="#b7791f" stroke-width="0.5"/>' +
        '<line x1="-10.6" y1="0" x2="5.2" y2="0" stroke="#fde08a" stroke-width="0.8" opacity="0.85"/>' +
        '<rect x="-14.4" y="-2.2" width="3.4" height="4.4" rx="0.8" fill="#f48fb1" stroke="#c2597c" stroke-width="0.45"/>' +
        '<rect x="-11.6" y="-2.2" width="2.2" height="4.4" fill="#cbd5e1" stroke="#64748b" stroke-width="0.45"/>' +
        '<polygon points="5.5,-2.2 10.2,0 5.5,2.2" fill="#f1d3a8" stroke="#b08956" stroke-width="0.45" stroke-linejoin="round"/>' +
        '<polygon points="8.6,-0.75 10.2,0 8.6,0.75" fill="#475569"/>' +
      '</g>' +
      '<path d="M56 17.6c7-5.8 18-7.4 33-2.6" fill="none" stroke="#52b788" stroke-width="0.9" stroke-dasharray="2 2.4" stroke-linecap="round" opacity="0.82"/>' +
      '<path d="M68 18.4c2-3.4 5.4-4 7-1.6-2 2.2-4.6 3-7 1.6z" fill="#52b788" stroke="#2d6a4f" stroke-width="0.45"/>' +
      '<circle cx="62" cy="8.8" r="1.2" fill="#f5b82e"/>' +
      '<circle cx="80" cy="10.2" r="1.15" fill="#38bdf8"/>' +
      '<path class="gleam" d="M56 6.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde08a"/>' +
      '<path class="gleam" d="M74.5 5.4l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#7dd3fc"/>' +
      '<path class="gleam" d="M89.5 11.2l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#a7f3d0"/>',

    newyear:
      '<g transform="translate(15 16.5) rotate(-30)">' +
        '<polygon points="-8.5,0 6.5,-6.2 6.5,6.2" fill="#d93829" stroke="#991b1b" stroke-width="0.6" stroke-linejoin="round"/>' +
        '<path d="M-2.2-2.5l1.8 5M2.4-4.2l1.6 8.4" stroke="#f6c453" stroke-width="1.45" stroke-linecap="round"/>' +
        '<ellipse cx="6.5" cy="0" rx="1.6" ry="6.2" fill="#f6c453" stroke="#b7791f" stroke-width="0.55"/>' +
        '<ellipse cx="6.5" cy="0" rx="0.85" ry="4.4" fill="#991b1b" opacity="0.65"/>' +
      '</g>' +
      '<path d="M26 11.2c6.4-4.4 13.8-4.4 19.6.6" fill="none" stroke="#f59e0b" stroke-width="1.35" stroke-linecap="round"/>' +
      '<path d="M28.5 14.4c7.2-1.8 14.8.4 20.6 5.2" fill="none" stroke="#ec4899" stroke-width="1.25" stroke-linecap="round"/>' +
      '<path d="M27.5 12.6c10.2-7.2 21.8-6.4 31.8 2.8" fill="none" stroke="#14b8a6" stroke-width="1.1" stroke-linecap="round"/>' +
      '<path d="M62 12.2c5.4-4.6 10.6-3.6 15 1.4s9.6 4.4 15-1" fill="none" stroke="#fbbf24" stroke-width="1.2" stroke-linecap="round" opacity="0.88"/>' +
      '<rect x="36" y="4.2" width="3.8" height="1.7" rx="0.4" transform="rotate(28 36 4.2)" fill="#e03131"/>' +
      '<rect x="48" y="6.8" width="3.6" height="1.7" rx="0.4" transform="rotate(-32 48 6.8)" fill="#38bdf8"/>' +
      '<rect x="42" y="19.2" width="3.5" height="1.6" rx="0.4" transform="rotate(-24 42 19.2)" fill="#f59e0b"/>' +
      '<rect x="61" y="18.6" width="3.6" height="1.6" rx="0.4" transform="rotate(34 61 18.6)" fill="#a78bfa"/>' +
      '<polygon points="73,6.6 75.5,8.6 73,10.6 70.5,8.6" fill="#fb7185"/>' +
      '<polygon points="84.5,17.2 87,19 84.5,20.8 82,19" fill="#34d399"/>' +
      '<circle cx="53.5" cy="18.4" r="1.25" fill="#fbbf24"/>' +
      '<circle cx="80" cy="6.2" r="1.15" fill="#e03131"/>' +
      '<path class="gleam" d="M31.5 3.6l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#ffe066"/>' +
      '<path class="gleam" d="M56.5 3.8l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#fda4af"/>' +
      '<path class="gleam" d="M77.5 11.4l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#ffe066"/>' +
      '<path class="gleam" d="M91.5 5.4l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#6ee7b7"/>',

    valentine:
      '<path d="M40 16.4c9.2-5.2 19.6-4.2 28.4 1 8.8 5.2 18.2 4.4 26.8-3.8" fill="none" stroke="#e8b86d" stroke-width="0.95" stroke-linecap="round" opacity="0.82"/>' +
      '<g transform="translate(29.5 12.2) rotate(12)">' +
        '<path d="M0-2.6c-2.6-4.2-8.4-2.8-8 1.8.4 4 5.4 7.4 8 9.6 2.6-2.2 7.6-5.6 8-9.6.4-4.6-5.4-6-8-1.8z" fill="#f48fb1" stroke="#be3f6c" stroke-width="0.65"/>' +
      '</g>' +
      '<g transform="translate(18.5 13.8) rotate(-14)">' +
        '<path d="M0-3.2c-3-4.8-9.6-3.2-9.2 2.2.4 4.6 6.2 8.6 9.2 11 3-2.4 8.8-6.4 9.2-11 .4-5.4-6.2-7-9.2-2.2z" fill="#e11d48" stroke="#9f1239" stroke-width="0.65"/>' +
        '<path d="M-5.8-1.4c-.4-2.1 1-3.4 2.8-3.2" fill="none" stroke="#fecdd3" stroke-width="1" stroke-linecap="round" opacity="0.85"/>' +
      '</g>' +
      '<g transform="translate(55 9.8) rotate(10)">' +
        '<path d="M0-1.4c-1.4-2.2-4.4-1.5-4.2 1 .2 2.1 2.8 3.9 4.2 5 1.4-1.1 4-2.9 4.2-5 .2-2.5-2.8-3.2-4.2-1z" fill="#fb7185" stroke="#be123c" stroke-width="0.45"/>' +
      '</g>' +
      '<g transform="translate(76 12) rotate(-12)">' +
        '<path d="M0-1.1c-1.1-1.7-3.4-1.1-3.2.8.2 1.6 2.2 3 3.2 3.8 1-.8 3-2.2 3.2-3.8.2-1.9-2.1-2.5-3.2-.8z" fill="#fda4af" stroke="#e11d48" stroke-width="0.4"/>' +
      '</g>' +
      '<circle cx="46.5" cy="19.6" r="1.2" fill="#f9a8d4"/>' +
      '<circle cx="67" cy="8.4" r="1.15" fill="#f3c669"/>' +
      '<circle cx="88" cy="10.2" r="1.2" fill="#fb7185" opacity="0.8"/>' +
      '<path class="gleam" d="M39.5 4.4l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#ffe082"/>' +
      '<path class="gleam" d="M63.5 13.6l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#fbcfe8"/>' +
      '<path class="gleam" d="M84.5 6l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z" fill="#ffe4e6"/>',

    easter:
      '<g transform="translate(12.2 14.2) rotate(-14)">' +
        '<ellipse cx="0" cy="0" rx="5.2" ry="7" fill="#60a5fa" stroke="#2563eb" stroke-width="0.6"/>' +
        '<path d="M-4.9-0.4l2 1.6 2-2 2 2 2-2 1.8 1.5" fill="none" stroke="#fef3c7" stroke-width="1.1" stroke-linecap="round" stroke-linejoin="round"/>' +
        '<circle cx="-1.5" cy="-3.6" r="1.1" fill="#dbeafe" opacity="0.78"/>' +
      '</g>' +
      '<g transform="translate(36.2 14.6) rotate(16)">' +
        '<ellipse cx="0" cy="0" rx="5.1" ry="6.8" fill="#c084fc" stroke="#7e22ce" stroke-width="0.6"/>' +
        '<path d="M-4.8-1h9.6M-4.9 1.8h9.8" stroke="#a7f3d0" stroke-width="1.15" stroke-linecap="round"/>' +
        '<polygon points="0,-1.8 1.4,0.4 0,2.6 -1.4,0.4" fill="#fef08a"/>' +
      '</g>' +
      '<g transform="translate(24.2 12.6)">' +
        '<ellipse cx="0" cy="0" rx="6.3" ry="8.4" fill="#fda4af" stroke="#e11d48" stroke-width="0.65"/>' +
        '<path d="M-5.9-0.5c2 1.8 4-1.8 5.9 0s4-1.8 5.9 0" fill="none" stroke="#fef08a" stroke-width="1.25" stroke-linecap="round"/>' +
        '<circle cx="-2.4" cy="-4.2" r="1.15" fill="#fff1f2" opacity="0.9"/>' +
        '<circle cx="2.6" cy="-3.4" r="1" fill="#34d399"/>' +
        '<circle cx="-2.2" cy="3.6" r="1.1" fill="#60a5fa"/>' +
        '<circle cx="2.4" cy="4.2" r="1.05" fill="#fde047"/>' +
      '</g>' +
      '<path d="M5 23.2c1.2-3.4 2.4-5.4 3.4-6.4M9.5 23.2c.2-2.6 1.2-4.8 2.4-6M18.6 23.2c-.8-2.4-1.8-4-3-4.8M29.8 23.2c.6-2.8 1.6-4.4 2.6-5.4M40.8 23.2c.8-3 2-4.6 3.4-5.6" fill="none" stroke="#4ade80" stroke-width="1.15" stroke-linecap="round"/>' +
      '<path d="M4.5 23.2c13-1 27-1 40 0 11 .8 25 .4 47-1.4" fill="none" stroke="#34d399" stroke-width="1.1" stroke-linecap="round" opacity="0.82"/>' +
      '<g transform="translate(64 16.4)">' +
        '<circle cx="0" cy="-2.2" r="1.35" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.35"/>' +
        '<circle cx="2.1" cy="-0.6" r="1.35" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.35"/>' +
        '<circle cx="1.3" cy="1.8" r="1.35" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.35"/>' +
        '<circle cx="-1.3" cy="1.8" r="1.35" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.35"/>' +
        '<circle cx="-2.1" cy="-0.6" r="1.35" fill="#f8fafc" stroke="#cbd5e1" stroke-width="0.35"/>' +
        '<circle cx="0" cy="0" r="1.45" fill="#fbbf24"/>' +
      '</g>' +
      '<circle cx="53.5" cy="9.6" r="1.2" fill="#f9a8d4"/>' +
      '<circle cx="77" cy="10.4" r="1.3" fill="#60a5fa"/>' +
      '<circle cx="88" cy="15.4" r="1.2" fill="#c084fc"/>' +
      '<path class="gleam" d="M49 5.6l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde047"/>' +
      '<path class="gleam" d="M72.5 5.4l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#a7f3d0"/>' +
      '<path class="gleam" d="M84.5 7.4l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z" fill="#fbcfe8"/>',

    halloween:
      '<path d="M21 6.4c.2-2.6 1.6-4.2 3.6-4.4-.6 1.8-.8 3.2-.6 4.6" fill="#6d8242" stroke="#465726" stroke-width="0.6" stroke-linecap="round" stroke-linejoin="round"/>' +
      '<path d="M24.2 6.2c3.8-1.4 6.2-.4 6.8 1.4.4 1.2-1 2.2-1.8 1.4-.7-.7.2-1.8 1.2-1.8" fill="none" stroke="#6d8242" stroke-width="0.95" stroke-linecap="round"/>' +
      '<ellipse cx="15.4" cy="14.6" rx="5.8" ry="7.8" fill="#d95f18" stroke="#9a3c0c" stroke-width="0.65"/>' +
      '<ellipse cx="28.6" cy="14.6" rx="5.8" ry="7.8" fill="#d95f18" stroke="#9a3c0c" stroke-width="0.65"/>' +
      '<ellipse cx="22" cy="14.8" rx="6.8" ry="8.4" fill="#f57c20" stroke="#a64410" stroke-width="0.65"/>' +
      '<path d="M18.6 8.2c-1.8 3.4-1.8 9.2 0 12.6M25.4 8.2c1.8 3.4 1.8 9.2 0 12.6" fill="none" stroke="#b84e14" stroke-width="0.55" opacity="0.65"/>' +
      '<path d="M17.2 12.8l2.2-1.8 1.1 2.4zM26.8 12.8l-2.2-1.8-1.1 2.4z" fill="#ffe066" stroke="#78350f" stroke-width="0.45" stroke-linejoin="round"/>' +
      '<path d="M17.4 17.6c1.4 1.6 3 2.2 4.6 2.2s3.2-.6 4.6-2.2l-1.6.4-1.4-.9-1.6.9-1.6-.9-1.4.9z" fill="#ffd43b" stroke="#78350f" stroke-width="0.45" stroke-linejoin="round"/>' +
      '<path d="M35.5 21.6c10.5 1 19-4.6 31-3.2 8.5 1 16 .2 26-3.2" fill="none" stroke="#6d8242" stroke-width="0.95" stroke-linecap="round" opacity="0.72"/>' +
      '<g transform="translate(50 9.4) rotate(-8)">' +
        '<path d="M-8 1.2C-5.8-2.4-2.8-2.6-1.4-1.2l.4-1.4 1 1.2 1-1.2.4 1.4c1.4-1.4 4.4-1.2 6.6 2.4-2-.4-3.4.2-4.2 1.4-1.2-.8-2.4-.8-3.8.2-1.4-1-2.6-1-3.8-.2-.8-1.2-2.2-1.8-4.2-1.4z" fill="#4c3d6b" stroke="#a78bfa" stroke-width="0.5" stroke-linejoin="round"/>' +
      '</g>' +
      '<circle cx="67.5" cy="11.2" r="2.2" fill="#f59e0b" opacity="0.76"/>' +
      '<circle cx="77" cy="14.6" r="1.5" fill="#a78bfa" opacity="0.82"/>' +
      '<path d="M89.2 6.6c-4.2.2-6.2 4.8-3.8 8.2 2.2 3.1 6.8 2.8 8.6-.4-3.2 1.2-6.2-.4-6.8-3.2-.5-2.2.4-3.8 2-4.6z" fill="#fcd34d" stroke="#d97706" stroke-width="0.45" stroke-linejoin="round"/>' +
      '<path class="gleam" d="M40.5 5.4l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#fde047"/>' +
      '<path class="gleam" d="M62 6.2l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fdba74"/>' +
      '<path class="gleam" d="M81 7.6l.6 1.6 1.6.6-1.6.6-.6 1.6-.6-1.6-1.6-.6 1.6-.6z" fill="#ddd6fe"/>',

    thanks:
      '<g transform="translate(21 13) rotate(-14)">' +
        '<path d="M0-10.2l1.8 4.2 3.8-1.8-1.2 4.6 4.6.4-2.8 3.2 3 2.4-4.8 1.2 1.2 3.4-4.8-.8V9.8h-1.6V6.6l-4.8.8 1.2-3.4-4.8-1.2 3-2.4-2.8-3.2 4.6-.4-1.2-4.6 3.8 1.8z" fill="#c94a1f" stroke="#8a2c0f" stroke-width="0.6" stroke-linejoin="round"/>' +
        '<path d="M0-6.8l1.2 2.9 2.4-1.1-.8 2.9 2.9.3-1.8 2 1.8 1.5-3.1.8.8 2-3.4-.5-3.4.5.8-2-3.1-.8 1.8-1.5-1.8-2 2.9-.3-.8-2.9 2.4 1.1z" fill="#f58220" opacity="0.65"/>' +
        '<path d="M0 9.6V-6.4M0 1.8L-5.4-1.2M0 1.8l5.4-1.2M0 4.6l-4 1.2M0 4.6l4 1.2" fill="none" stroke="#ffd8a8" stroke-width="0.6" stroke-linecap="round" opacity="0.82"/>' +
      '</g>' +
      '<g transform="translate(41 16) rotate(12)">' +
        '<path d="M-3.6-2.4h7.2c.2 3.4-1 6-3.6 7.4-2.6-1.4-3.8-4-3.6-7.4z" fill="#a45d2a" stroke="#6b3816" stroke-width="0.55"/>' +
        '<path d="M-4.4-2c0-2.4 2-3.6 4.4-3.6s4.4 1.2 4.4 3.6c-2.6.8-6.2.8-8.8 0z" fill="#d9a043" stroke="#8a5a18" stroke-width="0.55"/>' +
        '<path d="M-2.2-4.4l4.4 2.4M2.2-4.4l-4.4 2.4M0-5.4v3" fill="none" stroke="#8a5a18" stroke-width="0.4" opacity="0.7"/>' +
        '<path d="M0-5.6V-8" stroke="#6b3816" stroke-width="1" stroke-linecap="round"/>' +
      '</g>' +
      '<path d="M49 17.6c8.5-7 20.5-9.2 31-4 5.5 2.7 10 2.4 15-1.2" fill="none" stroke="#d9822b" stroke-width="0.85" stroke-dasharray="2 2.4" stroke-linecap="round" opacity="0.78"/>' +
      '<path d="M58 10.6c2.6-1.8 5.2-1.2 5.8 1-2.4 1.6-4.8 1.2-5.8-1z" fill="#f59e0b" stroke="#b45309" stroke-width="0.4"/>' +
      '<path d="M75.5 16.4c2.4-2.2 5.2-1.8 6 .4-2.2 1.8-4.8 1.6-6-.4z" fill="#dc4c24" stroke="#9a2c12" stroke-width="0.4"/>' +
      '<circle cx="67.5" cy="17.2" r="1.25" fill="#fbbf24"/>' +
      '<circle cx="88" cy="12" r="1.2" fill="#e85d22"/>' +
      '<path class="gleam" d="M36 5.6l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde08a"/>' +
      '<path class="gleam" d="M68 6.4l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#fdba74"/>' +
      '<path class="gleam" d="M84.5 6.8l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z" fill="#fde08a"/>',

    mother:
      '<path d="M22.8 19.8c4.4 2.8 10.6 2.8 20.2.2 11.4-2.8 25.2-2.4 41-.4" fill="none" stroke="#4f8a65" stroke-width="1.2" stroke-linecap="round"/>' +
      '<path d="M11.6 18.8c-2.6-1.8-3.2-4.6-1.2-5.4 1.8-.6 3.4 1.4 4 4.2l-2.8 1.2z" fill="#5aa074" stroke="#366647" stroke-width="0.5"/>' +
      '<path d="M27.6 19.6c3.2-2.2 6.8-1.6 7.8.8-2.6 1.8-5.6 1.6-7.8-.8z" fill="#68b082" stroke="#366647" stroke-width="0.5"/>' +
      '<g transform="translate(21 12.2) rotate(-14)">' +
        '<path d="M-8.6 0c-.8-3.2.8-6.4 3.2-5.6 1.2-2.6 3.6-2.8 5.4-1.2 1.8-1.6 4.2-1.4 5.4 1.2 2.4-.8 4 2.4 3.2 5.6-2.2 3.4-5.4 4.8-8.6 4.8S-6.4 3.4-8.6 0z" fill="#e64980" stroke="#a61e4d" stroke-width="0.55" stroke-linejoin="round"/>' +
        '<path d="M-6.4.6c-.4-2.4 1.2-4.4 2.8-3.8 1.2-1.8 2.6-2 3.6-.8 1-1.2 2.4-1 3.6.8 1.6-.6 3.2 1.4 2.8 3.8-1.8 2.2-4.2 3-6.4 3s-4.6-.8-6.4-3z" fill="#f783ac"/>' +
        '<path d="M-4.6-.8c.8-1.2 1.6-.8 2.2 0 .8-1.2 1.6-1.4 2.4-.4.8-1 1.6-.8 2.4.4.6-.8 1.4-1.2 2.2 0" fill="none" stroke="#fff0f6" stroke-width="0.95" stroke-linecap="round" stroke-linejoin="round" opacity="0.88"/>' +
        '<path d="M-3.4 4.6L0 8.2l3.4-3.6c-2.2.8-4.6.8-6.8 0z" fill="#4f8a65" stroke="#2f5c40" stroke-width="0.5"/>' +
      '</g>' +
      '<path d="M36.5 19.8l5.8-6.6" stroke="#4f8a65" stroke-width="1.05" stroke-linecap="round"/>' +
      '<path d="M40.6 13.8c-.2-2.8 1.8-4.6 4.4-4-.2 2.6-1.8 4.4-4.4 4z" fill="#f06595" stroke="#a61e4d" stroke-width="0.45"/>' +
      '<path d="M40 15.2l2.6-2.4-1.4 3.2z" fill="#4f8a65"/>' +
      '<path d="M58 10.6c2.2-1.8 4.8-1.4 5.4.8-2.2 1.4-4.4 1-5.4-.8z" fill="#faa2c1"/>' +
      '<path d="M74 15.2c2.2-2 4.8-1.6 5.6.4-2 1.6-4.4 1.4-5.6-.4z" fill="#f783ac"/>' +
      '<circle cx="66.5" cy="11.2" r="1.2" fill="#ffe3ec" stroke="#e64980" stroke-width="0.4"/>' +
      '<circle cx="86" cy="11.8" r="1.3" fill="#f4c55a" opacity="0.82"/>' +
      '<path class="gleam" d="M34.5 5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#ffe3ec"/>' +
      '<path class="gleam" d="M62 16.4l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#ffd8a8"/>' +
      '<path class="gleam" d="M82.5 6.8l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z" fill="#fcc2d7"/>',

    father:
      '<g transform="translate(21 13) rotate(-18)">' +
        '<polygon points="-3.4,-9.6 3.4,-9.6 2.2,-5.6 -2.2,-5.6" fill="#1e4e79" stroke="#6495c4" stroke-width="0.5" stroke-linejoin="round"/>' +
        '<polygon points="-2.2,-5.6 2.2,-5.6 4.4,6.4 0,10.6 -4.4,6.4" fill="#235b8c" stroke="#6da2d4" stroke-width="0.55" stroke-linejoin="round"/>' +
        '<path d="M-2.6-2.4l5-2.0M-3.3 1.8l6.3-2.5M-4.0 6.0l7.6-3.0" fill="none" stroke="#e6b85c" stroke-width="1.0" stroke-linecap="round"/>' +
        '<path d="M-2.9-0.1l5.6-2.2" fill="none" stroke="#a5d8ff" stroke-width="0.55" stroke-linecap="round" opacity="0.82"/>' +
        '<path d="M-1.2-8.2l2.4-.8" stroke="#a5d8ff" stroke-width="0.7" stroke-linecap="round" opacity="0.7"/>' +
      '</g>' +
      '<g transform="translate(41 13.8)">' +
        '<polygon points="-7,5 -4.4,-2.4 -0.4,1.2 3.2,-3.6 7,5" fill="#e2e8f0" stroke="#64748b" stroke-width="0.55" stroke-linejoin="round"/>' +
        '<rect x="-7.6" y="4.6" width="15.2" height="2.4" rx="0.6" fill="#335c81" stroke="#6da2d4" stroke-width="0.45"/>' +
      '</g>' +
      '<rect x="57" y="10.4" width="6.2" height="4.8" rx="1.2" fill="#d9a441" stroke="#8f6518" stroke-width="0.5"/>' +
      '<rect x="58.6" y="11.8" width="3" height="2" rx="0.4" fill="#f8e5a8" opacity="0.85"/>' +
      '<path d="M68 13.4h26" stroke="#6495c4" stroke-width="0.85" stroke-dasharray="2.4 2.6" stroke-linecap="round" opacity="0.72"/>' +
      '<path d="M74 11.4v4M82 11.8v3.2M90 11.4v4" stroke="#d9a441" stroke-width="0.9" stroke-linecap="round" opacity="0.85"/>' +
      '<path class="gleam" d="M31.5 4.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde08a"/>' +
      '<path class="gleam" d="M60.2 5.4l.6 1.5 1.5.6-1.5.6-.6 1.5-.6-1.5-1.5-.6 1.5-.6z" fill="#93c5fd"/>' +
      '<path class="gleam" d="M86 6.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde68a"/>',

    women:
      '<path d="M18.6 12.6c-.8 4.4-.6 8.2.4 11.2M32.4 14.4c-1.8 3.6-4.2 6.8-7.4 9.4" fill="none" stroke="#3b8262" stroke-width="1.35" stroke-linecap="round"/>' +
      '<path d="M18.8 23.6c-5-2.6-7.6-6.2-7.8-10.2 3.2 2 5.8 5.2 7.8 10.2z" fill="#4fa67f" stroke="#2c694e" stroke-width="0.5"/>' +
      '<path d="M19.8 23.6c3.4-3.8 7-6.4 11.4-7.4-2.8 3.6-6.4 6.2-11.4 7.4z" fill="#63bf95" stroke="#2c694e" stroke-width="0.5"/>' +
      '<g transform="translate(18.6 8.4) rotate(-8)">' +
        '<path d="M-4.6-2.4C-3.2-5.2-1.4-6.4 0-6.8c1.4.4 3.2 1.6 4.6 4.4-2.8 4-6.4 4-9.2 0z" fill="#f783ac" stroke="#c2255c" stroke-width="0.45"/>' +
        '<path d="M-5.2-3.4C-5.8 2-3.2 5.2 0 5.4c1.6-2.8 1.4-6.2-1.4-8.4-1.2-1-2.6-.8-3.8-.4z" fill="#f06595" stroke="#a61e4d" stroke-width="0.5"/>' +
        '<path d="M5.2-3.4C5.8 2 3.2 5.2 0 5.4c-1.6-2.8-1.4-6.2 1.4-8.4 1.2-1 2.6-.8 3.8-.4z" fill="#ff8787" stroke="#c92a2a" stroke-width="0.5"/>' +
        '<path d="M-3.2-2.2c.2 2 1 3.8 2 4.8" fill="none" stroke="#fff0f6" stroke-width="0.7" stroke-linecap="round" opacity="0.78"/>' +
      '</g>' +
      '<g transform="translate(34.2 10.6) rotate(22)">' +
        '<path d="M-3.6-1.8C-2.4-4.2-1-5.2 0-5.4c1 .2 2.4 1.2 3.6 3.6-2.2 3-5 3-7.2 0z" fill="#c084fc" stroke="#7e22ce" stroke-width="0.4"/>' +
        '<path d="M-4.2-2.6C-4.6 1.6-2.5 4.2 0 4.4c1.3-2.2 1.1-5-1.1-6.6-1-.8-2-.6-3.1-.4z" fill="#a855f7" stroke="#6b21a8" stroke-width="0.45"/>' +
        '<path d="M4.2-2.6C4.6 1.6 2.5 4.2 0 4.4c-1.3-2.2-1.1-5 1.1-6.6 1-.8 2-.6 3.1-.4z" fill="#d8b4fe" stroke="#7e22ce" stroke-width="0.45"/>' +
      '</g>' +
      '<path d="M46 19.6c10-6.2 21-7.4 33-2.6 5.2 2.1 10.4 1.8 15-1.4" fill="none" stroke="#d9a441" stroke-width="0.85" stroke-dasharray="1.8 2.4" stroke-linecap="round" opacity="0.76"/>' +
      '<ellipse cx="62" cy="11.8" rx="2.8" ry="1.1" transform="rotate(-24 62 11.8)" fill="#f783ac"/>' +
      '<circle cx="71.5" cy="17" r="1.25" fill="#c084fc"/>' +
      '<circle cx="84.5" cy="11.4" r="1.2" fill="#63bf95"/>' +
      '<path class="gleam" d="M47 6.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#fde08a"/>' +
      '<path class="gleam" d="M75.5 6.4l.7 1.7 1.7.7-1.7.7-.7 1.7-.7-1.7-1.7-.7 1.7-.7z" fill="#fbcfe8"/>' +
      '<path class="gleam" d="M90.5 13l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z" fill="#d8b4fe"/>'
  };
})();
;
// Small, self-contained decorations. The chat host only supplies an empty overlay.
(() => {
  'use strict'
  const key='megmeet.festival.v1'
  const calendar=window.megmeetCalendar
  const options=[
    {id:'auto',name:'自动'},{id:'cn',name:'仅国内'},
    {id:'world',name:'仅国际'},{id:'off',name:'关闭'}
  ]
  const events=new Map(calendar.list.map(item=>[item.id,item]))
  const roots=new Set()
  let timer, mode=read()
  function read(){
    try{
      const saved=localStorage.getItem(key)
      if(events.has(saved)||options.some(item=>saved===item.id))return saved
    }catch{}
    return 'auto'
  }
  function resolve(id){
    return events.has(id)?id:calendar.today(new Date(),id)
  }
  function draw(root,id){
    if(root.dataset.mmEvent===id)return
    window.renderFestival(root,id)
    root.querySelector('.mm-occasion')?.remove()
    root.dataset.mmEvent=id
    // Assets are local, static SVG fragments indexed only by known calendar ids.
    const artwork=events.has(id)&&window.megmeetOrnaments?.[id]
    if(!artwork)return
    const group=document.createElement('div')
    group.className='mm-occasion'
    group.innerHTML='<svg viewBox="0 0 100 26" aria-hidden="true" focusable="false">'+artwork+'</svg>'
    root.append(group)
  }
  function sync(){
    clearTimeout(timer)
    if(!roots.size)return
    const id=resolve(mode)
    for(const node of roots)draw(node,id)
    if(!events.has(mode)&&mode!=='off'){
      const next=new Date()
      next.setHours(24,0,0,0)
      timer=setTimeout(sync,Math.max(100,next.getTime()-Date.now()+50))
    }
  }
  function reload(){mode=read();sync()}
  function resume(){if(!document.hidden)sync()}
  function change(event){if(event.key===key||!event.key)reload()}
  function mount(root){
    if(!roots.size){
      mode=read()
      document.addEventListener('visibilitychange',resume)
      window.addEventListener('storage',change)
      window.addEventListener('focus',resume)
    }
    roots.add(root)
    sync()
    return ()=>{
      roots.delete(root)
      draw(root,'off')
      delete root.dataset.mmEvent
      if(!roots.size){
        clearTimeout(timer)
        window.removeEventListener('focus',resume)
        window.removeEventListener('storage',change)
        document.removeEventListener('visibilitychange',resume)
      }
    }
  }
  function openSettings(){
    if(document.querySelector('dialog.mm-seasons'))return
    let selected=mode
    const dialog=document.createElement('dialog')
    dialog.className='mm-seasons'
    dialog.setAttribute('aria-labelledby','mm-season-title')
    dialog.innerHTML=`
      <div class="mm-season-heading"><strong id="mm-season-title">节日装饰</strong><span>按本机日期显示</span></div>
      <div class="mm-season-modes" role="group" aria-label="节日范围"></div>
      <div class="mm-season-stage">
        <div class="mm-season-card">
          <div class="mm-festival" aria-hidden="true" inert></div>
          <strong></strong><small></small>
        </div>
      </div>
      <details class="mm-season-options">
        <summary>自定义节日</summary>
        <div class="mm-season-scope" role="group" aria-label="按地区自动显示"></div>
        <div class="mm-season-group">国内节日</div>
      <div class="mm-season-list" data-group="cn"></div>
      <div class="mm-season-group">国际节日</div>
      <div class="mm-season-list" data-group="world"></div>
      </details>
      <div class="mm-season-bottom">
        <span role="status"></span>
        <button class="mm-season-cancel">取消</button><button class="mm-season-save">保存</button>
      </div>`
    const get=s=>dialog.querySelector(s)
    const sample=get('.mm-festival')
    const detail=get('.mm-season-options')
    detail.open=mode!=='off'&&mode!=='auto'
    function update(){
      const id=resolve(selected)
      const event=events.get(id)
      draw(sample,id)
      for(const button of dialog.querySelectorAll('[data-mode]')){
        button.setAttribute('aria-pressed',button.dataset.mode===selected)
      }
      get('.mm-season-card strong').textContent=event?.name||(selected==='off'?'已关闭':'今天没有节日')
      get('.mm-season-card small').textContent=event?.when||(selected==='off'?'输入框保持简洁':'到节日时会自动显示')
      get('[role=status]').textContent=events.has(selected)?'保存后每天显示，选「自动」可恢复。':
        selected==='off'?'不显示节日装饰。':selected==='cn'?'仅在国内节日显示。':selected==='world'?'仅在国际节日显示。':'只在节日当天或节日期间显示。'
    }
    for(const item of [...options,...calendar.list]){
      const button=document.createElement('button')
      button.type='button'
      button.dataset.mode=item.id
      button.textContent=item.name
      if(item.when)button.title=item.when
      button.onclick=()=>{selected=item.id;update()}
      const group=item.group?'[data-group="'+item.group+'"]':
        item.id==='cn'||item.id==='world'?'.mm-season-scope':'.mm-season-modes'
      get(group).append(button)
    }
    dialog.addEventListener('keydown',event=>event.stopPropagation())
    dialog.addEventListener('click',event=>event.stopPropagation())
    get('.mm-season-cancel').onclick=()=>dialog.close()
    get('.mm-season-save').onclick=()=>{
      try{localStorage.setItem(key,selected)}
      catch{get('[role=status]').textContent='本地存储不可用，无法保存。';return}
      mode=selected
      sync()
      dialog.close()
    }
    dialog.onclose=()=>{draw(sample,'off');dialog.remove()}
    document.body.append(dialog)
    dialog.showModal()
    update()
  }
  window.megmeetSeasons={mount,openSettings}
})()
