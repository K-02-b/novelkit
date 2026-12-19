import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import { analysisView, sections } from './workSections'
import Login from './views/Login.vue'
import Overview from './views/Overview.vue'
import Reader from './views/Reader.vue'
import Editor from './views/Editor.vue'
import Glossary from './views/Glossary.vue'
import ImportBook from './views/ImportBook.vue'
import Settings from './views/Settings.vue'
import './style.css'

if (location.pathname === '/login') {
  createApp(Login).mount('#app')
} else {
  const router = createRouter({
    history: createWebHashHistory(),
    routes: [
      {
        path: '/overview',
        name: 'overview',
        alias: '/',
        component: Overview,
        meta: { title: '作品概览' },
      },
      {
        path: '/work/:work/reader/:num(\\d+)?',
        name: 'reader',
        component: Reader,
        props: true,
        meta: { title: '中英对照' },
      },
      { path: '/work/:work/:num(\\d+)?', redirect: (to) => ({ name: 'reader', params: to.params }) },
      {
        path: '/work/:work/edit/:num(\\d+)?',
        name: 'edit',
        component: Editor,
        props: true,
        meta: { title: '章节编辑' },
      },
      {
        path: '/work/:work/glossary',
        name: 'glossary',
        component: Glossary,
        props: true,
        meta: { title: '作品术语库' },
      },
      {
        path: '/work/:work/analysis',
        name: 'analysis',
        component: () => import('./views/BookAnalysis.vue'),
        props: true,
        meta: { title: '全书逐章分析' },
      },
      {
        path: '/work/:work/options',
        name: 'options',
        component: () => import('./views/BookOptions.vue'),
        props: true,
        meta: { title: '翻译选项' },
      },
      {
        path: '/work/:work/cover',
        name: 'cover',
        component: () => import('./views/CoverStudio.vue'),
        props: true,
        meta: { title: '总结与封面' },
      },
      { path: '/global-glossary', name: 'global', component: Glossary, meta: { title: '全局术语库' } },
      {
        path: '/styles',
        name: 'styles',
        component: () => import('./views/Styles.vue'),
        meta: { title: '文风参考库' },
      },
      { path: '/settings', name: 'settings', component: Settings, meta: { title: '设置' } },
      { path: '/import', name: 'import', component: ImportBook, meta: { title: '导入 EPUB' } },
      { path: '/:pathMatch(.*)*', redirect: '/overview' },
    ],
    scrollBehavior: (_, __, position) => position || { top: 0 },
  })

  router.afterEach((route, _, failure) => {
    if (failure) return
    const title = route.name === 'analysis' ? sections[analysisView(route.query)[0]] : route.meta.title
    document.title = [route.params.work, title, 'NovelKit'].filter(Boolean).join(' · ')
  })

  createApp(App).use(router).mount('#app')
}
