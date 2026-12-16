<script setup>
defineProps({ work: String, selected: Object, plan: Object, planError: String })
</script>

<template>
  <aside class="studio-art">
    <div v-if="selected" class="official">
      <img :src="selected.url" alt="当前正式封面" />
    </div>
    <div v-else class="book-shape" aria-hidden="true">
      <svg viewBox="0 0 240 350" preserveAspectRatio="none" fill="none">
        <circle cx="155" cy="214" r="36" fill="#edc88b" />
        <g stroke="#fff2d2" stroke-width=".6" opacity=".42">
          <circle v-for="r of [43, 50, 57]" :key="r" cx="155" cy="214" :r="r" />
          <path d="M26 188h72m87-4h26M44 195h36m100-18h35M26 203h92M15 209h49" />
        </g>
        <path
          d="M0 217Q33 196 53 205T81 212Q108 200 123 214T148 218L166 222L180 212L212 216L240 195V350H0Z"
          fill="#6f9388"
        />
        <path
          d="M0 226L26 215L52 227L69 221L112 241L142 233L169 234L202 220L216 222L240 207V350H0Z"
          fill="#366e67"
        />
        <path
          d="M0 237L17 240L36 232L52 237L66 233L88 239L108 241L122 248L240 246V350H0Z"
          fill="#92b1a1"
        />
        <g stroke="#efd09a" stroke-width="1.4">
          <path d="M108 251h42m-32 5h46m-54 4h35m-22 5h35m-42 6h24m-16 4h14m-18 5h9" />
        </g>
        <path d="M0 207L20 214L35 228L51 234L78 256L95 263L57 265L89 277L41 285L0 286Z" fill="#164e4b" />
        <path
          d="M240 212L218 228L201 230L179 249L165 252L216 263L163 282L197 285L143 291L125 319L240 320Z"
          fill="#154d4b"
        />
        <path
          d="M0 266L21 270L53 284L64 282L98 298L141 304L169 300L199 279L240 268V350H0Z"
          fill="#123738"
        />
        <rect x="17" y="12" width="211" height="326" stroke="#f9d69e" stroke-width=".8" opacity=".68" />
        <path d="M90 32H113M131 32H154M122 28l4 4-4 4-4-4Z" stroke="#e9cd9c" />
      </svg>
      <span class="print">{{ work }}</span>
    </div>
    <div class="caption">
      <strong>{{ selected ? '当前正式封面' : '封面版式示意' }}</strong>
      <small v-if="plan"
        >{{ plan.chapters.toLocaleString() }} 章 · {{ plan.chars.toLocaleString() }} 字</small
      >
      <small v-else class="warn">{{ planError || '尚无可分析的原文' }}</small>
    </div>
  </aside>
</template>

<style scoped>
.studio-art {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: clamp(20px, 3vw, 42px);
  border-radius: var(--radius);
  gap: 26px;
  background: radial-gradient(ellipse at 50% 34%, var(--lift), var(--field));
  border: 1px solid var(--line);
}
.book-shape,
.official {
  position: relative;
  width: min(100%, 246px);
  box-shadow:
    0 21px 28px -12px #040e0dd1,
    4px 7px 15px #070e0c36;
  border-radius: 3px 7px 7px 3px;
  overflow: hidden;
}
.official img {
  width: 100%;
  max-height: 390px;
  object-fit: contain;
  display: block;
}
.book-shape {
  container-type: inline-size;
  aspect-ratio: 24/35;
  background: linear-gradient(160deg, #0d3235 3%, #295755 34%, #5e8974 70%);
}
.book-shape svg {
  display: block;
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
}
.book-shape::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(
    to right,
    #040e1166,
    transparent 2%,
    #fff1 3%,
    #020d1640 4%,
    transparent 5%
  );
}
.print {
  position: absolute;
  inset: 14% 10% auto 12%;
  text-align: center;
  font:
    500 10cqw/1.45 'Songti SC',
    'Noto Serif CJK SC',
    serif;
  letter-spacing: 0.13em;
  color: #f9ebce;
  overflow: hidden;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  text-shadow: 1px 2px #0002;
}
.caption {
  text-align: center;
  display: grid;
  gap: 4px;
}
@media (max-width: 790px) {
  .studio-art {
    padding: 12px 18px;
    flex-direction: row;
    gap: 18px;
    justify-content: flex-start;
  }
  .book-shape,
  .official {
    width: 64px;
    flex: none;
    box-shadow: 0 6px 13px #0002;
  }
  .official img {
    max-height: 94px;
  }
  .caption {
    text-align: left;
  }
}
</style>
