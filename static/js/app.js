/* ============================================================
   DBA 慢查询诊疗台 · 阶段2 前端应用
   Vue3（CDN，全局构建）+ highlight.js（CDN）
   hash 路由：#/  #/order/{id}  #/workshop/{id}  #/report
   ============================================================ */
const API = '';
const USER_ID = 1;

/* ---------------- 基础工具 ---------------- */
function fmtNum(n) {
  if (n === null || n === undefined || n === '') return '-';
  const num = Number(n);
  if (Number.isNaN(num)) return String(n);
  return num.toLocaleString('en-US');
}

function escapeHtml(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function req(url, options) {
  const res = await fetch(API + url, options || {});
  if (!res.ok) {
    let msg = '请求失败（HTTP ' + res.status + '）';
    try {
      const data = await res.json();
      msg = data.detail || data.message || msg;
    } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  return res.json();
}

const CATEGORY_LABEL = {
  index: '索引类',
  rewrite: 'SQL 改写',
  split: '拆分类',
  cache: '缓存类'
};

Vue.createApp({
  data() {
    return {
      page: 'home',
      routeOrderId: null,
      loading: false,
      submitting: false,
      error: '',
      toast: '',

      stats: {},
      orders: [],
      sortBy: 'affected_users',
      statusFilter: '',

      detail: null,
      report: null,

      // 工坊选择状态
      selectedCodes: [],
      indexTable: 'orders',
      indexColumns: [],
      indexType: 'normal',
      newSql: '',
      splitDimension: 'time_range',
      cacheKey: '',
      cacheTtl: 300,

      result: null,
      advKnowledge: null, advOrders: [], advSuggestions: [], advHistory: [],
      advQuestion: '', advOrderId: null, advLoading: false, advResult: null, advRebuilding: false
    };
  },

  computed: {
    /* SQL 语法高亮（highlight.js 不可用时退化为纯文本） */
    sqlHtml() {
      const sql = this.detail && this.detail.order ? this.detail.order.sql_text : '';
      if (!sql) return '';
      if (window.hljs && window.hljs.highlight) {
        try {
          return window.hljs.highlight(sql, { language: 'sql', ignoreIllegals: true }).value;
        } catch (e) {
          return escapeHtml(sql);
        }
      }
      return escapeHtml(sql);
    },

    /* 分数环：conic-gradient 依据得分着色 */
    ringStyle() {
      if (!this.result) return {};
      const score = Number(this.result.score) || 0;
      let color = '#dc2626';
      if (score >= 85) color = '#16a34a';
      else if (score >= 60) color = '#f59e0b';
      return {
        background: 'conic-gradient(' + color + ' ' + score + '%, #e5e7eb 0)'
      };
    },

    /* 当前所选目标表的可选列 */
    currentTableColumns() {
      if (!this.detail || !this.detail.tables) return [];
      const hit = this.detail.tables.find(t => t.table_name === this.indexTable);
      return hit ? hit.columns : [];
    }
  },

  mounted() {
    window.addEventListener('hashchange', this.handleRoute);
    this.handleRoute();
  },

  methods: {
    fmt(n) { return fmtNum(n); },

    /* ---------------- 路由 ---------------- */
    handleRoute() {
      const hash = (location.hash || '#/').replace(/^#/, '');
      const parts = hash.split('/').filter(Boolean);
      this.error = '';
      this.result = null;

      if (parts.length === 0) {
        this.page = 'home';
        this.loadHome();
      } else if (parts[0] === 'order' && parts[1]) {
        this.page = 'order';
        this.routeOrderId = Number(parts[1]);
        this.loadDetail(this.routeOrderId);
      } else if (parts[0] === 'workshop' && parts[1]) {
        this.page = 'workshop';
        this.routeOrderId = Number(parts[1]);
        this.loadDetail(this.routeOrderId).then(() => this.consumeFill(this.routeOrderId));
      } else if (parts[0] === 'report') {
        this.page = 'report';
        this.loadReport();
      } else if (parts[0] === 'advisor') {
        this.page = 'advisor';
        this.loadAdvisor();
      } else {
        this.page = 'home';
        this.loadHome();
      }
      window.scrollTo({ top: 0 });
    },

    go(hash) {
      if (location.hash === hash) this.handleRoute();
      else location.hash = hash;
    },

    /* ---------------- 消息 ---------------- */
    showToast(msg) {
      this.toast = msg;
      if (this._toastTimer) clearTimeout(this._toastTimer);
      this._toastTimer = setTimeout(() => { this.toast = ''; }, 2200);
    },

    /* ---------------- 数据加载 ---------------- */
    async loadHome() {
      this.loading = true;
      try {
        const [stats, list] = await Promise.all([
          req('/api/stats'),
          req('/api/orders?sort=' + encodeURIComponent(this.sortBy) +
              (this.statusFilter ? '&status=' + encodeURIComponent(this.statusFilter) : ''))
        ]);
        this.stats = stats || {};
        this.orders = (list && list.items) || [];
      } catch (e) {
        this.error = e.message;
      } finally {
        this.loading = false;
      }
    },

    async loadOrders() {
      this.loading = true;
      try {
        const list = await req('/api/orders?sort=' + encodeURIComponent(this.sortBy) +
          (this.statusFilter ? '&status=' + encodeURIComponent(this.statusFilter) : ''));
        this.orders = (list && list.items) || [];
      } catch (e) {
        this.error = e.message;
      } finally {
        this.loading = false;
      }
    },

    async loadDetail(id) {
      this.detail = null;
      this.selectedCodes = [];
      this.result = null;
      try {
        const data = await req('/api/orders/' + id);
        data.highlights = data.highlights || [];
        data.tables = data.tables || [];
        data.interventions = data.interventions || [];
        this.detail = data;
        // 建索引默认选第一张表
        this.indexTable = data.tables.length ? data.tables[0].table_name : 'orders';
        this.indexColumns = [];
        this.indexType = 'normal';
        this.newSql = (data.order && data.order.sql_text) || '';
        this.splitDimension = 'time_range';
        this.cacheKey = '';
        this.cacheTtl = 300;
      } catch (e) {
        this.error = e.message;
      }
    },

    async loadReport() {
      this.loading = true;
      try {
        const data = await req('/api/report/' + USER_ID);
        data.rule_hit_rate = data.rule_hit_rate || [];
        data.timeline = data.timeline || [];
        data.progress = data.progress || {
          total_orders: 0, closed_orders: data.closed_orders || 0, remain_orders: 0,
          closed_rate: 0, by_status: { pending: 0, processing: 0, closed: 0 },
        };
        data.progress.by_status = data.progress.by_status || { pending: 0, processing: 0, closed: 0 };
        data.verdict_dist = data.verdict_dist || { pass: 0, review: 0, reject: 0 };
        data.advisor = data.advisor || {
          total: 0, with_citations: 0, linked_orders: 0, avg_latency_ms: 0,
          mode: '', mode_label: '', mode_dist: [], recent: [],
        };
        data.advisor.mode_dist = data.advisor.mode_dist || [];
        data.advisor.recent = data.advisor.recent || [];
        this.report = data;
      } catch (e) {
        this.error = e.message;
      } finally {
        this.loading = false;
      }
    },

    /* ---------------- 详情页交互 ---------------- */
    rowClass(r) {
      const extra = String(r.extra || '').toLowerCase();
      if (String(r.type || '').toUpperCase() === 'ALL') return 'row-danger';
      if (extra.indexOf('using filesort') >= 0 || extra.indexOf('using temporary') >= 0) return 'row-warning';
      if (Number(r.rows_examined) > 100000) return 'row-caution';
      return '';
    },

    typeClass(type) {
      const t = String(type || '').toUpperCase();
      if (t === 'ALL') return 'type-all';
      if (t === 'INDEX') return 'type-index';
      if (t === 'RANGE') return 'type-range';
      return 'type-good';
    },

    copySql() {
      const sql = this.detail && this.detail.order ? this.detail.order.sql_text : '';
      if (!sql) return;
      const done = () => this.showToast('SQL 已复制到剪贴板');
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(sql).then(done).catch(() => this.fallbackCopy(sql, done));
      } else {
        this.fallbackCopy(sql, done);
      }
    },

    fallbackCopy(text, done) {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand('copy');
        done();
      } catch (e) {
        this.error = '复制失败，请手动选中 SQL 复制';
      }
      document.body.removeChild(ta);
    },

    /* ---------------- 工坊：手段选择 ---------------- */
    isSelected(code) {
      return this.selectedCodes.indexOf(code) >= 0;
    },

    isLocked(code) {
      const max = (this.detail && this.detail.max_interventions) || 3;
      return !this.isSelected(code) && this.selectedCodes.length >= max;
    },

    toggleCode(code) {
      const idx = this.selectedCodes.indexOf(code);
      if (idx >= 0) {
        this.selectedCodes.splice(idx, 1);
      } else {
        const max = (this.detail && this.detail.max_interventions) || 3;
        if (this.selectedCodes.length >= max) {
          this.showToast('最多选择 ' + max + ' 项干预手段');
          return;
        }
        this.selectedCodes.push(code);
        if (code === 'rewrite_sql' && !this.newSql && this.detail) {
          this.newSql = this.detail.order.sql_text;
        }
      }
      this.result = null;
    },

    categoryLabel(cat) {
      return CATEGORY_LABEL[cat] || cat || '';
    },

    titleOf(code) {
      const list = (this.detail && this.detail.interventions) || [];
      const hit = list.find(i => i.code === code);
      return hit ? hit.title : code;
    },

    paramSummary(code) {
      if (code === 'add_index') {
        if (!this.indexColumns.length) return '未选列';
        const typeMap = { normal: '普通', composite: '联合', covering: '覆盖' };
        return this.indexTable + '(' + this.indexColumns.join(', ') + ') · ' + (typeMap[this.indexType] || this.indexType);
      }
      if (code === 'rewrite_sql') return this.newSql ? '已填写改写 SQL' : '未填写';
      if (code === 'split_query') {
        const map = { time_range: '按时间范围', id_range: '按 ID 区间', two_step: '先主表后明细' };
        return map[this.splitDimension] || this.splitDimension;
      }
      if (code === 'add_cache') {
        return (this.cacheKey || '未填缓存键') + ' · TTL ' + this.cacheTtl + 's';
      }
      return '';
    },

    /* ---------------- 工坊：索引列选择 ---------------- */
    resetColumns() {
      this.indexColumns = [];
      this.result = null;
    },

    toggleColumn(col) {
      const idx = this.indexColumns.indexOf(col);
      if (idx >= 0) this.indexColumns.splice(idx, 1);
      else this.indexColumns.push(col);
      this.result = null;
    },

    moveColumn(idx, delta) {
      const target = idx + delta;
      if (target < 0 || target >= this.indexColumns.length) return;
      const arr = this.indexColumns.slice();
      const tmp = arr[idx];
      arr[idx] = arr[target];
      arr[target] = tmp;
      this.indexColumns = arr;
      this.result = null;
    },

    /* ---------------- 工坊：提交评分 ---------------- */
    barWidth(rows) {
      const before = this.result ? Number(this.result.rows_before) || 0 : 0;
      const val = Number(rows) || 0;
      if (!before || !val) return '2%';
      const pct = Math.round((val / before) * 100);
      return Math.max(2, Math.min(100, pct)) + '%';
    },

    async submitPlan() {
      if (!this.detail) return;
      if (!this.selectedCodes.length) {
        this.showToast('请至少选择一项干预手段');
        return;
      }
      if (this.isSelected('add_index') && !this.indexColumns.length) {
        this.showToast('创建索引需要勾选索引列');
        return;
      }
      if (this.isSelected('rewrite_sql') && !this.newSql.trim()) {
        this.showToast('改写 SQL 需要填写新的 SQL 语句');
        return;
      }
      if (this.isSelected('add_cache') && !this.cacheKey.trim()) {
        this.showToast('增加缓存需要填写缓存键');
        return;
      }

      const params = {};
      if (this.isSelected('add_index')) {
        params.add_index = {
          table: this.indexTable,
          index_columns: this.indexColumns.slice(),
          index_type: this.indexType
        };
      }
      if (this.isSelected('rewrite_sql')) {
        params.rewrite_sql = { new_sql: this.newSql.trim() };
      }
      if (this.isSelected('split_query')) {
        params.split_query = { split_dimension: this.splitDimension };
      }
      if (this.isSelected('add_cache')) {
        params.add_cache = { cache_key: this.cacheKey.trim(), ttl: Number(this.cacheTtl) || 300 };
      }

      this.submitting = true;
      this.error = '';
      try {
        const resp = await req('/api/submissions', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            order_id: this.detail.order.id,
            user_id: USER_ID,
            intervention_codes: this.selectedCodes.slice(),
            params: params
          })
        });
        resp.comments = resp.comments || [];
        this.result = resp;
        if (this.detail && this.detail.order) {
          this.detail.order.status = resp.order_status;
          this.detail.order.status_label = resp.order_status_label;
        }
        this.showToast('评分完成：' + resp.score + ' 分 · ' + resp.verdict_label);
        this.refreshStats();
      } catch (e) {
        this.error = e.message;
      } finally {
        this.submitting = false;
      }
    },

    async refreshStats() {
      try {
        this.stats = await req('/api/stats');
      } catch (e) { /* 静默失败，不影响主流程 */ }
    },

    /* ---------------- AI 诊断顾问（阶段3） ---------------- */
    async loadAdvisor() {
      this.advLoading = true;
      try {
        this.advKnowledge = await req('/api/advisor/knowledge');
        await Promise.all([this.loadAdvOrders(), this.loadAdvSuggestions(), this.loadAdvHistory()]);
      } catch (e) {
        this.error = '顾问初始化失败：' + e.message;
      } finally {
        this.advLoading = false;
      }
    },

    async loadAdvOrders() {
      if (this.advOrders.length) return;
      const data = await req('/api/orders');
      this.advOrders = data.items || [];
    },

    async loadAdvSuggestions() {
      const q = this.advOrderId ? ('?order_id=' + this.advOrderId) : '';
      const data = await req('/api/advisor/suggestions' + q);
      this.advSuggestions = data.items || [];
    },

    async loadAdvHistory() {
      const data = await req('/api/advisor/history?limit=8');
      this.advHistory = data.items || [];
    },

    setAdvQuestion(q) { this.advQuestion = q; },

    async askAdvisor() {
      const question = (this.advQuestion || '').trim();
      if (!question) return;
      this.advLoading = true;
      this.error = '';
      try {
        this.advResult = await req('/api/advisor/ask', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ question: question, order_id: this.advOrderId || null, user_id: 1 })
        });
        await this.loadAdvHistory();
      } catch (e) {
        this.error = '提问失败：' + e.message;
      } finally {
        this.advLoading = false;
      }
    },

    async rebuildIndex() {
      this.advRebuilding = true;
      try {
        const res = await req('/api/advisor/index', { method: 'POST' });
        this.showToast(res.message || '索引已重建');
        this.advKnowledge = await req('/api/advisor/knowledge');
      } catch (e) {
        this.error = '重建索引失败：' + e.message;
      } finally {
        this.advRebuilding = false;
      }
    },

    fillWorkshop() {
      const fill = this.advResult && this.advResult.fill;
      const order = this.advResult && this.advResult.order;
      if (!fill || !order) { this.showToast('当前回答没有可回填的建议'); return; }
      sessionStorage.setItem('advisor_fill', JSON.stringify({
        order_id: order.id,
        intervention_codes: fill.intervention_codes || [],
        index_table: fill.index_table || '',
        index_columns: fill.index_columns || [],
        index_type: fill.index_type || 'normal',
        new_sql: fill.new_sql || '',
        params: fill.params || {}
      }));
      this.go('#/workshop/' + order.id);
    },

    consumeFill(orderId) {
      const raw = sessionStorage.getItem('advisor_fill');
      if (!raw) return;
      sessionStorage.removeItem('advisor_fill');
      let fill = null;
      try { fill = JSON.parse(raw); } catch (e) { return; }
      if (!fill || fill.order_id !== orderId || !this.detail) return;
      const max = this.detail.max_interventions || 3;
      this.selectedCodes = (fill.intervention_codes || []).slice(0, max);
      const tableHit = (this.detail.tables || []).find(t => t.table_name === fill.index_table);
      if (tableHit) this.indexTable = fill.index_table;
      this.indexColumns = (fill.index_columns || []).slice();
      this.indexType = fill.index_type || 'normal';
      if (fill.new_sql) this.newSql = fill.new_sql;
      const sp = (fill.params || {}).split_query;
      if (sp && sp.split_dimension) this.splitDimension = sp.split_dimension;
      const ac = (fill.params || {}).add_cache;
      if (ac) {
        if (ac.cache_key) this.cacheKey = ac.cache_key;
        if (ac.ttl) this.cacheTtl = ac.ttl;
      }
      this.showToast('已按顾问建议预填方案，请核对后提交');
    }
  }
}).mount('#app');