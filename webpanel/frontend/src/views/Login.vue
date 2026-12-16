<script setup>
import { BookOpen, LockKeyhole } from '@lucide/vue'
const query = new URLSearchParams(location.search)
const next = query.get('next') || '/' + location.hash
document.title = '登录 · NovelKit'
</script>
<template>
  <main class="login">
    <form action="/login" method="post" class="card section stack">
      <div class="row brand">
        <span class="logo"><BookOpen :size="22" /></span>NovelKit
      </div>
      <div>
        <h1>登录小说英译工作台</h1>
        <p class="muted">请输入面板访问令牌。登录后可在「设置」中配置模型订阅或 API Key。</p>
      </div>
      <input type="hidden" name="next" :value="next" />
      <label
        >访问令牌<input
          name="token"
          type="password"
          required
          autofocus
          autocomplete="current-password"
          placeholder="面板访问令牌"
      /></label>
      <p class="alert" role="alert" v-if="query.has('failed')">访问令牌不正确，请重新输入。</p>
      <button type="submit" class="primary"><LockKeyhole />进入面板</button>
    </form>
  </main>
</template>
<style scoped>
.login {
  display: grid;
  min-height: 100dvh;
  place-items: center;
  padding: 22px;
}
form {
  width: min(100%, 400px);
  box-shadow: var(--shadow);
}
.brand {
  padding: 0;
  justify-content: start;
}
h1 {
  font-size: 22px;
  margin-bottom: 6px;
}
</style>
