// The page "Group suggestions" and the badge of a card that has a suggestion.

const BASE = '/api/x/auto-group/';
const CHANGED = 'x.auto-group.changed';
const EMPTY = 'No suggestions: every agent has a group, or none could be placed.';

const styled = (el, styles) => {
  Object.assign(el.style, styles);
  return el;
};

function stateLines(data) {
  const lines = [];
  if (!data.hub) lines.push(`Suggestions are made on ${data.hub_name}`);
  else if (!data.enabled) lines.push('Off: set enabled = true in [plugins.auto-group]');
  if (data.hub && !data.model) lines.push('No model configured');
  if (data.hub && data.model) lines.push(`Calls today: ${data.spent} / ${data.max_per_day}`);
  if (data.hub && data.error) lines.push(`Last model call failed: ${data.error.text}`);
  return lines;
}

function view(el, _state, api) {
  const { sdk } = api;
  const doc = el.ownerDocument;
  const make = (tag, content, styles = {}) => {
    const node = styled(doc.createElement(tag), styles);
    if (content) sdk.ui.text(node, content);
    return node;
  };
  const box = make('div', '', { maxWidth: '48rem', overflowWrap: 'anywhere' });
  el.append(box);
  let gone = false;
  let asked = 0;

  async function send(path, item, buttons, done) {
    for (const button of buttons) button.disabled = true;
    try {
      await sdk.api.post(BASE + path, { ref: item.ref }, { via: 'click' });
      if (done) sdk.ui.toast(done);
    } catch (failure) {
      sdk.ui.toast(failure.message, { tone: 'error' });
    }
    await load();
  }

  function row(item) {
    const node = make('li', '', {
      display: 'flex',
      flexWrap: 'wrap',
      alignItems: 'center',
      gap: '0.75rem',
      padding: '0.75rem 0',
      borderTop: '1px solid var(--border)',
    });
    node.setAttribute('data-testid', 'ag-row');
    node.setAttribute('data-ref', item.ref);
    const words = make('div', '', { flex: '1 1 16rem', minWidth: '0' });
    const target = item.new_group ? `new group "${item.group_name}"` : item.group_name;
    const percent = `${Math.round(item.confidence * 100)}%`;
    words.append(
      make('strong', item.name || item.sid),
      make('div', item.title, {
        whiteSpace: 'nowrap',
        overflow: 'hidden',
        textOverflow: 'ellipsis',
      }),
      make('div', item.place),
      make('div', `→ ${target} · ${percent}`, { fontWeight: '600' }),
      make('div', item.why),
    );
    words.children[2].className = 'muted';
    words.children[4].className = 'muted';
    const actions = make('div', '', { display: 'flex', gap: '0.5rem' });
    const buttons = [make('button', 'Accept'), make('button', 'Dismiss')];
    const [yes, no] = buttons;
    yes.className = 'btn primary';
    no.className = 'btn';
    yes.setAttribute('data-testid', 'ag-accept');
    no.setAttribute('data-testid', 'ag-dismiss');
    for (const button of buttons) button.type = 'button';
    yes.addEventListener('click', () =>
      send('accept', item, buttons, `Moved to ${item.group_name}`),
    );
    no.addEventListener('click', () => send('dismiss', item, buttons));
    actions.append(...buttons);
    node.append(words, actions);
    return node;
  }

  function paint(data) {
    const lines = stateLines(data).map((line) => {
      const node = make('p', line);
      node.className = 'muted';
      return node;
    });
    const list = make('ul', '', { listStyle: 'none', margin: '0', padding: '0' });
    list.append(...data.suggestions.map(row));
    const empty = data.hub && !data.suggestions.length;
    box.replaceChildren(...lines, empty ? make('p', EMPTY) : list);
  }

  async function load() {
    const turn = ++asked;
    try {
      const data = await sdk.api.get(`${BASE}suggestions`);
      if (!gone && turn === asked) paint(data);
    } catch (failure) {
      if (!gone && turn === asked) box.replaceChildren(make('p', failure.message));
    }
  }

  const reload = () => load();
  const visible = () => doc.visibilityState === 'visible' && load();
  const off = sdk.events.on(CHANGED, reload);
  doc.addEventListener('visibilitychange', visible);
  load();
  return {
    update() {},
    focus() {
      box.querySelector('button')?.focus();
    },
    destroy() {
      gone = true;
      off();
      doc.removeEventListener('visibilitychange', visible);
      box.remove();
    },
  };
}

export function register(sdk) {
  const known = new Map(); // ref -> the name of the suggested group
  const fetchBadges = () =>
    sdk.api.get(`${BASE}suggestions`).then(
      (data) => {
        known.clear();
        for (const item of data.suggestions) known.set(item.ref, item.group_name);
        sdk.badges.refresh();
      },
      () => {},
    );
  fetchBadges();
  sdk.events.on(CHANGED, fetchBadges);
  sdk.points.contribute('core.pages', {
    id: 'auto-group',
    title: 'Group suggestions',
    icon: 'diamond',
    route: '/app/x/auto-group',
    section: 'more',
    load: async () => view,
  });
  sdk.points.contribute('core.badges', {
    id: 'auto-group',
    place: 'card',
    order: 50,
    render(card) {
      const name = card.group_id ? null : known.get(card.ref);
      if (!name) return null;
      return { glyph: 'diamond', text: `→ ${name}`, tone: 'info', label: 'suggested group' };
    },
  });
}
