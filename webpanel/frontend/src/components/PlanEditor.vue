<script setup>
import { computed, ref } from 'vue'
import { Plus, Trash2 } from '@lucide/vue'
import { editPlan, names, nextRule, planValues } from '../planning'
import PlanLexicon from './PlanLexicon.vue'

const props = defineProps({ item: Object, busy: Boolean })
const emit = defineEmits(['save', 'cancel'])
const term = props.item.kind === 'term'
const form = ref(editPlan(props.item))
const original = JSON.stringify(form.value)
defineExpose({ dirty: () => JSON.stringify(form.value) !== original })
const max = 999999999
const invalidAliases = computed(() => {
  if (term) return false
  const aliases = names(form.value.aliases)
  return aliases.length > 12 || aliases.some((name) => name.length > 64)
})

function save() {
  if (!props.busy && !invalidAliases.value) emit('save', planValues(form.value))
}
</script>

<template>
  <form class="stack" @submit.prevent="save">
    <fieldset class="stack" :disabled="busy">
      <div class="row between wrap tight">
        <strong>{{ item.id ? '编辑规划' : '新增规划' }}</strong>
        <button type="button" class="small ghost" @click="$emit('cancel')">取消</button>
      </div>
      <template v-if="term">
        <div class="fields">
          <label
            >原词<input v-model.trim="form.entity" required maxlength="64" placeholder="如 灵脉"
          /></label>
          <label
            >语境（可选）<input v-model.trim="form.context" maxlength="120" placeholder="留空为固定译名"
          /></label>
        </div>
        <small>多义词请为每种含义分别新增一条规划，沿用术语库已有的语境名称。</small>
        <PlanLexicon v-if="form.entity === item.entity" :item="item" />
        <label
          >词义<textarea
            v-model.trim="form.truth"
            required
            maxlength="600"
            rows="3"
            placeholder="如 横贯山脉的能量通道"
          />
        </label>
      </template>
      <template v-else>
        <div class="fields">
          <label
            >人物或对象<input v-model.trim="form.entity" required maxlength="64" placeholder="如 九爷"
          /></label>
          <label>别名（可选）<input v-model.trim="form.aliases" placeholder="多个用顿号分隔" /></label>
        </div>
        <small v-if="invalidAliases" class="warn">别名最多 12 个，每个最多 64 字。</small>
        <label
          >属性名<input
            v-model.trim="form.attribute"
            required
            maxlength="64"
            placeholder="如 意识构成、真名规则"
        /></label>
        <label
          >属性内容<textarea
            v-model.trim="form.truth"
            required
            maxlength="600"
            rows="3"
            placeholder="如 三个意识共用一具身体"
          />
        </label>
      </template>
      <div class="bounds">
        <label
          >{{ term ? '首次适用章' : '属性成立章'
          }}<input type="number" min="0" :max="max" v-model.number="form.established_from" required
        /></label>
        <label
          >读者知晓章<input type="number" min="0" :max="max" v-model.number="form.revealed_at" required
        /></label>
      </div>
      <small v-if="term"
        >第 0 章为简介。可在揭露词义前先用中性译名。请确保语境名称和各阶段指令不泄露后文。</small
      >
      <small v-else
        >第 0 章为简介。属性可先存在、后揭露。请在下方分别填写各阶段可让翻译模型看到的指令。</small
      >
      <div class="stack tight">
        <div v-for="(rule, i) in form.rules" :key="i" class="entry stack">
          <div class="row between tight">
            <strong>{{ term ? '译法' : '指令' }} {{ i + 1 }}</strong>
            <button
              type="button"
              class="small ghost danger"
              v-if="form.rules.length > 1"
              :aria-label="(term ? '移除译法 ' : '移除指令 ') + (i + 1)"
              @click="form.rules.splice(i, 1)"
            >
              <Trash2 />移除
            </button>
          </div>
          <div class="bounds">
            <label
              >起始章<input v-model.number="rule.start" type="number" min="0" :max="max" required
            /></label>
            <label
              >结束章（含）<input
                v-model.number="rule.end"
                type="number"
                :min="rule.start"
                :max="max"
                placeholder="不限"
            /></label>
          </div>
          <label v-if="term"
            >英文译名<input
              v-model.trim="rule.translation"
              required
              maxlength="160"
              placeholder="如 Ley Line"
          /></label>
          <label
            >{{ term ? '翻译指令（可选）' : '翻译指令'
            }}<textarea
              v-model.trim="rule.instruction"
              :required="!term"
              maxlength="400"
              rows="3"
              :placeholder="
                term ? '如 仅用于地脉，人体经络另译。' : '如 保留人称的异常切换，不要自行统一。'
              "
            />
          </label>
          <details
            v-if="!term"
            :open="!!(rule.viewpoint || rule.scene || rule.start_paragraph || rule.end_paragraph)"
          >
            <summary>段落、视角与场景限制</summary>
            <div class="stack tight">
              <div class="bounds">
                <label
                  >首章起始段<input
                    type="number"
                    v-model.number="rule.start_paragraph"
                    min="1"
                    :max="max"
                    placeholder="章首"
                /></label>
                <label
                  >末章结束段<input
                    type="number"
                    v-model.number="rule.end_paragraph"
                    :disabled="rule.end == null || rule.end === ''"
                    :min="(rule.start === rule.end && rule.start_paragraph) || 1"
                    :max="max"
                    placeholder="章末"
                /></label>
              </div>
              <label
                >限定视角<input
                  v-model.trim="rule.viewpoint"
                  maxlength="32"
                  placeholder="人物名，留空不限"
              /></label>
              <label
                >适用场景<input
                  v-model.trim="rule.scene"
                  maxlength="120"
                  placeholder="如 仅在与船长对话时"
              /></label>
              <small>由模型结合场景判断是否采用指令。请勿在早期的指令或场景说明中透露后文。</small>
            </div>
          </details>
        </div>
        <button
          type="button"
          class="small"
          v-if="form.rules.length < 16"
          @click="form.rules.push(nextRule(form.rules.at(-1)))"
        >
          <Plus />{{ term ? '添加分章译法' : '添加指令' }}
        </button>
      </div>
      <details v-if="term" :open="!!form.alternatives.length">
        <summary>备选译名 · {{ form.alternatives.length }} 个</summary>
        <div class="stack tight">
          <div v-for="(option, i) of form.alternatives" :key="i" class="stack entry">
            <label>备选译名<input v-model.trim="option.translation" required maxlength="160" /></label>
            <label>取舍理由<textarea v-model.trim="option.reason" maxlength="400" rows="2" /></label>
            <button type="button" class="small ghost danger" @click="form.alternatives.splice(i, 1)">
              移除备选
            </button>
          </div>
          <button
            type="button"
            class="small"
            v-if="form.alternatives.length < 8"
            @click="form.alternatives.push({ translation: '', reason: '' })"
          >
            <Plus />添加备选译名
          </button>
        </div>
      </details>
      <details :open="!!form.evidence.length">
        <summary>原文依据 · {{ form.evidence.length }} 处</summary>
        <div class="stack tight">
          <div v-for="(point, i) of form.evidence" :key="i" class="stack entry">
            <div class="bounds">
              <label
                >来源章号<input type="number" min="0" :max="max" v-model.number="point.chapter" required
              /></label>
              <label
                >原文段号<input
                  type="number"
                  min="1"
                  :max="max"
                  v-model.number="point.paragraph"
                  required
              /></label>
            </div>
            <label
              >原文引句<textarea
                maxlength="240"
                rows="2"
                v-model.trim="point.quote"
                required
                placeholder="逐字复制同一段中的引句"
              />
            </label>
            <button type="button" class="small ghost danger" @click="form.evidence.splice(i, 1)">
              移除引句
            </button>
          </div>
          <button
            type="button"
            class="small"
            v-if="form.evidence.length < 12"
            @click="form.evidence.push({ chapter: 1, paragraph: 1, quote: '' })"
          >
            <Plus />添加引句
          </button>
        </div>
      </details>
      <label>规划理由（可选）<textarea v-model.trim="form.reason" maxlength="400" rows="2" /></label>
      <small v-if="item.status === 'approved'" class="warn">编辑后需要再次确认才能参与翻译。</small>
      <button type="submit" class="primary" :disabled="invalidAliases">保存为待审核</button>
    </fieldset>
  </form>
</template>

<style scoped>
.bounds {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
</style>
