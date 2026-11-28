const homeState = {
  account: null,
  featuredActivities: [],
  matchedActivities: [],
  //: "index" = activity 索引（主路径）；"legacy" = 索引未就绪时的兜底
  matchSource: "index",
  matchNote: "",
  cards: [],
};

document.addEventListener("DOMContentLoaded", async () => {
  homeState.account = await loadCurrentAccount();
  await Promise.all([
    loadFeaturedActivities(),
    loadPersonalData(),
  ]);
  renderHome();
});

async function loadCurrentAccount() {
  const response = await fetchJson("/api/account/profile");
  if (response.ok && response.data?.status_label === "active" && response.data?.user_uid) {
    return response.data;
  }
  return null;
}

async function loadFeaturedActivities() {
  const response = await fetchJson("/api/activities?page=1&page_size=3");
  homeState.featuredActivities = response.ok ? (response.data.items || []) : [];
}

async function loadPersonalData() {
  if (!homeState.account?.user_uid) {
    homeState.cards = [];
    homeState.matchedActivities = [];
    homeState.matchNote = "";
    return;
  }
  const [cardsResponse, indexResponse] = await Promise.all([
    fetchJson("/api/user/cards"),
    fetchJson("/api/activity-index/matches?page_size=20"),
  ]);
  homeState.cards = cardsResponse.ok ? (cardsResponse.data.items || []) : [];

  if (indexResponse.ok) {
    homeState.matchSource = "index";
    homeState.matchNote = "";
    homeState.matchedActivities = indexResponse.data.items || [];
    return;
  }

  // 索引是派生视图，未建好（503）时退回旧的卡交集匹配，保证首页不空窗。
  if (indexResponse.data?.error_code === "ACTIVITY_INDEX_NOT_READY") {
    homeState.matchSource = "legacy";
    homeState.matchNote = "活动索引未就绪，暂用旧匹配";
    const legacyResponse = await fetchJson("/api/account/activity-matches");
    homeState.matchedActivities = legacyResponse.ok ? (legacyResponse.data.items || []) : [];
    return;
  }

  homeState.matchSource = "index";
  homeState.matchNote = indexResponse.error || "";
  homeState.matchedActivities = [];
}

function renderHome() {
  renderHero();
  renderNextActions();
  renderRecommendedActivities();
  renderPersonalArea();
}

function renderHero() {
  const title = document.getElementById("home-hero-title");
  const copy = document.getElementById("home-hero-copy");
  const actions = document.getElementById("home-hero-actions");
  const statusTitle = document.getElementById("home-status-title");
  const statusChips = document.getElementById("home-status-chips");
  const statusList = document.getElementById("home-status-list");

  if (homeState.account) {
    title.textContent = "欢迎回来，接着把你感兴趣的活动推进下去";
    copy.textContent = "首页现在更像你的个人入口：先看和你相关的匹配活动，再决定去账户页、公开列表，还是继续补充自己的卡。";
    actions.innerHTML = `
      <a class="primary-button" href="/account">查看我的账户</a>
      <a class="ghost-button" href="/activities">继续浏览公开活动</a>
      <a class="ghost-button" href="/cards/new">补充我的卡</a>
    `;
    statusTitle.textContent = `当前账户 ${homeState.account.email || "已登录用户"}`;
    statusChips.innerHTML = `
      <span class="badge badge-ready">已登录</span>
      <span class="badge badge-online">${escapeHtml(String(homeState.cards.length))} 张卡</span>
      <span class="badge badge-online">${escapeHtml(String(homeState.matchedActivities.length))} 条匹配</span>
      ${homeState.matchNote ? `<span class="badge badge-pending">${escapeHtml(homeState.matchNote)}</span>` : ""}
    `;
    statusList.innerHTML = `
      <div class="hero-step">
        <strong>优先处理匹配活动</strong>
        <p>你已经有账户了，最值得先看的通常是和现有卡更接近的活动。</p>
      </div>
      <div class="hero-step">
        <strong>公开列表仍可继续逛</strong>
        <p>如果今天想扩大范围，再去公开活动页筛更多银行或卡组织。</p>
      </div>
    `;
    return;
  }

  title.textContent = "先快速浏览公开活动，再决定要不要登录";
  copy.textContent = "首页只负责帮你进入正确路径。先看精选活动和推荐流程，确认值得继续后，再去公开活动页深逛，或者直接登录查看完整规则。";
  actions.innerHTML = `
    <a class="primary-button" href="/activities">先看公开活动</a>
    <a class="ghost-button" href="/register">登录查看完整规则</a>
    <a class="ghost-button" href="/cards/new">先看看怎么加卡</a>
  `;
  statusTitle.textContent = "当前按访客视角浏览";
  statusChips.innerHTML = `
    <span class="badge badge-pending">未登录</span>
    <span class="badge badge-online">${escapeHtml(String(homeState.featuredActivities.length))} 条精选</span>
  `;
  statusList.innerHTML = `
    <div class="hero-step">
      <strong>先看公开摘要</strong>
      <p>不用先登录，就能判断这批活动里有没有值得继续追的机会。</p>
    </div>
    <div class="hero-step">
      <strong>确认感兴趣再登录</strong>
      <p>登录后会自动解锁完整参与条件、步骤和风险提示，不需要提前投入太多动作。</p>
    </div>
  `;
}

function renderNextActions() {
  const title = document.getElementById("home-next-title");
  const grid = document.getElementById("home-next-grid");

  const cards = homeState.account ? [
    {
      label: "回到账户页",
      strong: "先确认账户状态和通知",
      copy: "如果你准备继续跟活动，先看邮箱、激活状态和通知开关是不是已经就绪。",
    },
    {
      label: "继续补卡",
      strong: homeState.cards.length ? "补齐更多持卡信息" : "先添加第一张卡",
      copy: homeState.cards.length
        ? "你已经有卡了，再补几张常用卡，后面匹配出来的结果会更完整。"
        : "录入自己的卡之后，账户页和活动详情页才能开始给你更接近的判断。",
    },
    {
      label: "回到公开活动",
      strong: "继续用完整视角筛活动",
      copy: "现在你已经登录，可以直接去公开活动页浏览，再从详情页决定是否参与。",
    },
  ] : [
    {
      label: "先看精选",
      strong: "从首页的精选活动开始",
      copy: "先看值不值得追，再决定是否深入到公开活动页或直接打开详情。",
    },
    {
      label: "再去公开活动页",
      strong: "需要时再用筛选器缩小范围",
      copy: "银行、卡组织和关键词筛选更适合已经知道自己想找什么的时候。",
    },
    {
      label: "最后再登录",
      strong: "确认感兴趣后再解锁完整细节",
      copy: "登录应该是后一步，而不是进入首页就被迫处理的第一步。",
    },
  ];

  title.textContent = homeState.account ? "你现在最值得先做的 3 件事" : "推荐浏览顺序";
  grid.innerHTML = cards.map((item) => `
    <div class="highlight-card">
      <span>${escapeHtml(item.label)}</span>
      <strong>${escapeHtml(item.strong)}</strong>
      <p>${escapeHtml(item.copy)}</p>
    </div>
  `).join("");
}

function renderRecommendedActivities() {
  const title = document.getElementById("home-recommend-title");
  const copy = document.getElementById("home-recommend-copy");
  const list = document.getElementById("home-recommend-list");
  const personalized = Boolean(homeState.account && homeState.matchedActivities.length);

  title.textContent = personalized
    ? "优先看这些和你更接近的活动"
    : "先从这几条精选活动开始";
  copy.textContent = personalized
    ? "按卡 + 地区 + 名额筛选出的匹配结果，按每月可拿价值排序，优先看它们更容易产生明确结论。"
    : "首页只放少量精选，不和公开活动页抢角色；如果想完整浏览，再进入公开活动列表。";
  list.innerHTML = personalized
    ? renderMatchedCards(homeState.matchedActivities, { limit: 3 })
    : renderActivityCards(homeState.featuredActivities, { emptyTitle: "现在还没有可推荐的活动" });
}

function renderPersonalArea() {
  const title = document.getElementById("home-personal-title");
  const copy = document.getElementById("home-personal-copy");
  const summary = document.getElementById("home-personal-summary");
  const list = document.getElementById("home-personal-list");

  if (!homeState.account) {
    title.textContent = "登录后这里会变成你的个人入口";
    copy.textContent = "登录之后，这里会切换成你的卡片进度、匹配活动和下一步建议。";
    summary.innerHTML = `
      <article class="status-tile">
        <h4>账户</h4>
        <p>用邮件链接登录后，首页会直接识别你的状态并改成已登录视角。</p>
      </article>
      <article class="status-tile">
        <h4>卡片</h4>
        <p>录入自己的卡以后，系统才知道哪些活动和你更接近。</p>
      </article>
      <article class="status-tile">
        <h4>匹配</h4>
        <p>回到账户页或首页时，会优先把更相关的活动推到前面。</p>
      </article>
    `;
    list.innerHTML = `
      <div class="empty-state public-empty-state">
        <strong>现在还是访客视角</strong>
        <p>你可以先看左侧精选活动，也可以直接登录后让首页切换成更个性化的入口。</p>
        <div class="form-actions top-gap">
          <a class="primary-button" href="/register">登录 / 注册</a>
          <a class="ghost-button" href="/activities">先看公开活动</a>
        </div>
      </div>
    `;
    return;
  }

  title.textContent = "你的卡片与匹配进度";
  copy.textContent = "这里把你当前最相关的进度浓缩在首页，不需要每次都先进公开活动页。";
  summary.innerHTML = `
    <article class="status-tile">
      <h4>${escapeHtml(String(homeState.cards.length))} 张已录入卡</h4>
      <p>${homeState.cards.length ? "已经可以开始做更有针对性的活动筛选。" : "还没开始录卡，建议先补第一张。"}</p>
    </article>
    <article class="status-tile">
      <h4>${escapeHtml(String(homeState.matchedActivities.length))} 条匹配活动</h4>
      <p>${homeState.matchedActivities.length ? "可以先看这些更有机会命中的活动。" : "暂时还没匹配出来，可能需要更多卡或更多已上线活动。"}</p>
    </article>
    <article class="status-tile">
      <h4>继续动作</h4>
      <p>${homeState.cards.length ? "去账户页管理卡片，或回公开活动页扩大浏览范围。" : "先添加我的卡，再回来会更有意义。"}</p>
    </article>
  `;
  list.innerHTML = homeState.matchedActivities.length
    ? renderMatchedCards(homeState.matchedActivities, { limit: 3 })
    : `
      <div class="empty-state">
        你已经登录，但当前还没有可展示的匹配活动。可以先去添加更多卡，或者直接浏览公开活动。
      </div>
    `;
}

function renderActivityCards(items, { emptyTitle }) {
  if (!items.length) {
    return `<div class="empty-state">${escapeHtml(emptyTitle)}</div>`;
  }
  return items.map((activity) => `
    <article class="activity-card public-activity-card">
      <div class="activity-card-header">
        <div class="activity-card-copy">
          <p class="activity-card-kicker">${escapeHtml(activity.event_type_label || "公开活动")}</p>
          <div class="activity-card-title-row">
            <h4>${escapeHtml(activity.title || "活动")}</h4>
            ${renderEstimatedValueBadge(activity.estimated_value_amount)}
          </div>
          <p class="muted activity-card-summary">${escapeHtml(activity.summary || activity.reward_detail || activity.event_type_label || "-")}</p>
        </div>
        <span class="badge badge-online">${escapeHtml(activity.lifecycle_status_label || "online")}</span>
      </div>
      <div class="activity-card-meta">
        <span class="meta-pill">${escapeHtml(activity.issuer_bank_name || activity.issuer_bank_code || "-")}</span>
        <span class="meta-pill">截止 ${escapeHtml(formatBeijingDate(activity.end_at))}</span>
      </div>
      <div class="activity-card-actions top-gap">
        <a class="primary-button" href="/activities/${encodeURIComponent(activity.id)}">查看活动详情</a>
        <a class="ghost-button" href="/activities">去公开活动页继续筛</a>
      </div>
    </article>
  `).join("");
}

const MATCH_REASON_LABELS = {
  region_missing: "未填所在地区",
  issue_region_missing: "未填发卡地",
};

function formatPlainAmount(value) {
  const number = Number(value || 0);
  return String(Math.round(number * 100) / 100);
}

/**
 * 渲染匹配活动。索引结果和旧的卡交集结果都走这里：
 * 旧结果带 `activity` 字段，索引结果带 `monthly_value` / `confidence_reasons`。
 */
function renderMatchedCards(matches, { limit = 3 } = {}) {
  return matches.slice(0, limit).map((match) => {
    const legacy = Boolean(match.activity);
    const activity = legacy ? match.activity || {} : {};
    const activityId = legacy ? activity.id : match.activity_id;
    const title = legacy ? activity.title : match.title;
    const monthlyValue = legacy ? activity.estimated_value_amount : match.monthly_value;
    const detail = legacy
      ? activity.summary || activity.reward_detail || activity.event_type_label || ""
      : match.detail || "";
    const matchedCardLabels = (match.matched_cards || [])
      .map((card) => card.card_name || card.alias || card.product_name || card.product_code || "已录入卡片")
      .map((label) => `<span class="meta-pill">${escapeHtml(label)}</span>`)
      .join("");
    const reasons = (match.confidence_reasons || []).map((reason) => MATCH_REASON_LABELS[reason] || reason);
    const degraded = !legacy && match.confidence === "degraded"
      ? `<span class="badge badge-pending">${escapeHtml((reasons.join("，") || "资料不全") + "，已放宽匹配")}</span>`
      : '<span class="badge badge-ready">已命中</span>';
    const warnings = (match.warnings || [])
      .map((warning) => `<span class="badge badge-pending">${escapeHtml(warning)}</span>`)
      .join("");
    const tiers = legacy
      ? ""
      : (match.tiers || [])
          .slice(0, 3)
          .map(
            (tier) =>
              `<span class="meta-pill">满 ${formatPlainAmount(tier.threshold_amount)} 减 ${formatPlainAmount(
                tier.discount_amount
              )}</span>`
          )
          .join("");
    return `
      <article class="activity-card public-activity-card">
        <div class="activity-card-header">
          <div class="activity-card-copy">
            <p class="activity-card-kicker">匹配活动</p>
            <div class="activity-card-title-row">
              <h4>${escapeHtml(title || "活动")}</h4>
              <span class="value-badge">月约 ¥${escapeHtml(formatPlainAmount(monthlyValue))}</span>
            </div>
            <p class="muted activity-card-summary">${escapeHtml(detail || "按你的持卡与地区筛出的活动，进详情页看完整规则。")}</p>
          </div>
          ${degraded}
        </div>
        <div class="activity-card-meta">
          ${matchedCardLabels}
          ${tiers}
          ${!legacy && match.value_score ? `<span class="meta-pill">价值分 ${match.value_score}/9</span>` : ""}
          ${warnings}
        </div>
        <div class="activity-card-actions top-gap">
          <a class="primary-button" href="/activities/${encodeURIComponent(activityId)}">查看活动详情</a>
          <a class="ghost-button" href="/account">去账户页继续处理</a>
        </div>
      </article>
    `;
  }).join("");
}

function renderEstimatedValueBadge(amount) {
  if (amount === null || amount === undefined || amount === "") {
    return "";
  }
  return `<span class="value-badge">${escapeHtml(formatEstimatedValue(amount))}</span>`;
}
