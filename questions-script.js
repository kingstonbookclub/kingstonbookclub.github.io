// Filters the question sets on the discussion questions page. Everything is
// already in the page, so the search is just a show/hide over what's there.
document.addEventListener('DOMContentLoaded', function () {
    const search = document.getElementById('questions-search');
    const list = document.getElementById('questions-list');
    const count = document.getElementById('questions-count');
    const empty = document.getElementById('questions-empty');
    if (!search || !list) return;

    const sets = Array.from(list.querySelectorAll('.qset'));
    const years = Array.from(list.querySelectorAll('.questions-year'));
    const total = sets.length;

    // Index each meeting once: its heading plus every question in it.
    const haystacks = new Map();
    sets.forEach(function (set) {
        haystacks.set(set, set.textContent.toLowerCase().replace(/\s+/g, ' '));
    });

    const label = function (n) {
        return n === 1 ? '1 meeting' : n + ' meetings';
    };

    const apply = function (termRaw) {
        const term = termRaw.trim().toLowerCase();
        let shown = 0;

        sets.forEach(function (set) {
            const hit = term === '' || haystacks.get(set).indexOf(term) !== -1;
            set.hidden = !hit;
            if (hit) shown++;
            // Opening every match would be a wall of text; let the reader choose.
            if (term !== '' && hit) set.open = false;
        });

        // Hide a year heading once nothing is left under it.
        years.forEach(function (year) {
            let node = year.nextElementSibling;
            let any = false;
            while (node && !node.classList.contains('questions-year')) {
                if (node.classList.contains('qset') && !node.hidden) any = true;
                node = node.nextElementSibling;
            }
            year.hidden = !any;
        });

        if (count) {
            count.textContent = term === ''
                ? label(total)
                : label(shown) + ' matching “' + termRaw.trim() + '”';
        }
        if (empty) empty.hidden = shown !== 0;
    };

    let pending;
    search.addEventListener('input', function () {
        window.clearTimeout(pending);
        pending = window.setTimeout(function () { apply(search.value); }, 120);
    });

    search.addEventListener('keydown', function (event) {
        if (event.key === 'Escape') {
            search.value = '';
            apply('');
        }
    });

    // Deep link: /questions.html#m-2026-12-12 opens that meeting.
    const target = window.location.hash && document.querySelector(window.location.hash);
    if (target && target.classList.contains('qset')) {
        target.open = true;
        target.scrollIntoView({ block: 'start' });
    }
});
