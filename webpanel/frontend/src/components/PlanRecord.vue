<script setup>
import { chapterTitle } from '../book'
import { planReviewDecisions, ruleRange } from '../planning'
import PlanLexicon from './PlanLexicon.vue'

defineProps({ item: Object, busy: Boolean, batch: Boolean })
defineEmits(['edit', 'change', 'jump'])
const statusLabels = { pending: '待审核', approved: '已确认', rejected: '已忽略' }
</script>

<template>
  <article class="entry stack">
    <div class="row wrap between tight">
      <div class="row tight">
        <slot /><strong>{{ item.entity }} · {{ item.attribute }}</strong>
      </div>
      <small v-if="item.status === 'approved' && (item.stale || item.blocked)" class="warn"
        >已暂停</small
      >
      <small v-else :class="{ accent: item.status === 'approved' }">{{
        statusLabels[item.status]
      }}</small>
    </div>
    <small v-if="item.aliases?.length">别名 · {{ item.aliases.join('、') }}</small>
    <p>{{ item.truth }}</p>
    <small
      >{{ chapterTitle(item.established_from) }} {{ item.kind === 'term' ? '适用' : '成立' }} ·
      {{ chapterTitle(item.revealed_at) }} 揭露</small
    >
    <div v-for="(rule, i) of item.rules" :key="i" class="pair stack tight">
      <small class="accent"
        >{{ ruleRange(rule) }}{{ rule.viewpoint ? ' · ' + rule.viewpoint + '视角' : '' }}</small
      >
      <small v-if="rule.scene">适用场景 · {{ rule.scene }}</small>
      <strong v-if="rule.translation" lang="en" class="en">{{ rule.translation }}</strong>
      <p v-if="rule.instruction">{{ rule.instruction }}</p>
    </div>
    <small v-if="item.reason">{{ item.reason }}</small>
    <small v-if="item.manual || item.model">{{ item.manual ? '人工维护' : item.model }}</small>
    <small v-if="item.review" :class="{ warn: item.review.decision === 'pending' }">
      {{ planReviewDecisions[item.review.decision] || '需人工核对' }}
      <template v-if="item.review.model"> · {{ item.review.model }}</template>
      · {{ item.review.reason }}
    </small>
    <p v-if="item.stale" class="warn">依据有变，已暂停使用。请编辑核对。</p>
    <p v-if="item.blocked" class="warn">{{ item.blocked }}</p>
    <PlanLexicon v-if="item.kind === 'term'" :item="item" />
    <details v-if="item.alternatives?.length">
      <summary>备选译名 · {{ item.alternatives.length }} 个</summary>
      <div class="stack tight">
        <div v-for="(other, i) of item.alternatives" :key="i" class="stack tight pair">
          <span lang="en" class="en">{{ other.translation }}</span>
          <small v-if="other.reason">{{ other.reason }}</small>
        </div>
      </div>
    </details>
    <details v-if="item.evidence?.length">
      <summary>原文依据 · {{ item.evidence.length }} 处</summary>
      <div class="stack tight">
        <div class="pair" v-for="(ref, i) in item.evidence" :key="i">
          <small v-if="item.review?.evidence?.includes(i)" class="accent">审核引用</small>
          <p>{{ ref.quote }}</p>
          <button
            class="inline"
            :data-link="`evidence-${ref.chapter}-${ref.paragraph}`"
            @click="$emit('jump', ref, $event.currentTarget)"
          >
            {{ chapterTitle(ref.chapter) }} · 原文第 {{ ref.paragraph }} 段
          </button>
        </div>
      </div>
    </details>
    <details v-if="item.impact?.length">
      <summary>回查已译正文 · {{ item.impact_count }} 处</summary>
      <div class="stack tight">
        <small
          >以下段落可能受影响，可前往中英对照核对并局部重译。{{
            item.impact_count > item.impact.length ? '仅列出前 ' + item.impact.length + ' 处。' : ''
          }}</small
        >
        <div class="row wrap tight">
          <button
            v-for="(ref, i) of item.impact"
            :key="i"
            class="small"
            :data-link="`impact-${ref.chapter}-${ref.paragraph}`"
            @click="$emit('jump', ref, $event.currentTarget)"
          >
            {{ chapterTitle(ref.chapter) }} · 第 {{ ref.paragraph }} 段
          </button>
        </div>
      </div>
    </details>
    <details v-if="item.history?.length">
      <summary>历史版本 · {{ item.history.length }}</summary>
      <div class="stack tight">
        <div v-for="(old, i) of item.history" :key="i" class="stack tight pair">
          <small>{{ old.at }} · {{ statusLabels[old.status] }}</small>
          <span>{{ old.attribute }} · {{ old.truth }}</span>
          <small v-if="old.review?.reason">
            {{ planReviewDecisions[old.review.decision] || '审核理由' }}
            <template v-if="old.review.model"> · {{ old.review.model }}</template>
            · {{ old.review.reason }}
          </small>
          <small v-for="(rule, k) of old.rules" :key="k">{{
            [ruleRange(rule), rule.translation, rule.viewpoint, rule.scene, rule.instruction]
              .filter(Boolean)
              .join(' · ')
          }}</small>
        </div>
      </div>
    </details>
    <div v-if="!batch" class="row wrap tight">
      <button
        class="small primary"
        v-if="item.status === 'pending'"
        :disabled="busy || !!item.blocked || item.stale"
        @click="$emit('change', 'approve')"
      >
        确认使用
      </button>
      <button
        class="small"
        v-if="item.status === 'rejected'"
        :disabled="busy"
        @click="$emit('change', 'restore')"
      >
        移回待审核
      </button>
      <button class="small" v-else :disabled="busy" @click="$emit('edit')">编辑</button>
      <button
        class="small ghost danger"
        v-if="item.status !== 'rejected'"
        :disabled="busy"
        @click="$emit('change', 'reject')"
      >
        {{ item.status === 'approved' ? '停用' : '忽略' }}
      </button>
    </div>
  </article>
</template>
