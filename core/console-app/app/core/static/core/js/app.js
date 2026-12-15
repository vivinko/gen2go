// Gen2Go console scripts (loaded after Bootstrap, Feather and vendor/sb-admin/scripts.js).
window.addEventListener('DOMContentLoaded', () => {
    // Feather icons (<i data-feather="...">)
    if (window.feather) {
        feather.replace();
    }

    // Bootstrap tooltips and popovers
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => new bootstrap.Tooltip(el));
    document.querySelectorAll('[data-bs-toggle="popover"]').forEach(el => new bootstrap.Popover(el));

    // On narrow screens, close the side navigation when the content is tapped
    const content = document.getElementById('layoutSidenav_content');
    if (content) {
        content.addEventListener('click', () => {
            if (window.innerWidth < 992 && document.body.classList.contains('sb-sidenav-toggled')) {
                document.body.classList.remove('sb-sidenav-toggled');
            }
        });
    }

    // Highlight the side navigation link for the current page
    const path = window.location.pathname.replace(/\/+$/, '') || '/';
    document.querySelectorAll('#sidenavAccordion a.nav-link[href]').forEach(link => {
        const linkPath = new URL(link.href, window.location.href).pathname.replace(/\/+$/, '') || '/';
        if (linkPath === path) {
            link.classList.add('active');
        }
    });

    // Tables (<table id="datatablesSimple">): paging, search, Japanese labels
    const table = document.getElementById('datatablesSimple');
    if (table && window.simpleDatatables) {
        const dataTable = new simpleDatatables.DataTable(table, {
            perPage: 50,
            perPageSelect: [30, 50, 100, 200],
            labels: {
                placeholder: '検索キーワード...',
                searchTitle: '検索する',
                pageTitle: '{page}ページ',
                perPage: '件／ページ',
                noRows: 'データがありません',
                info: '表示中: {start}～{end}件目　全体: {rows}件',
                noResults: '検索条件にマッチするデータがありません',
            },
        });
        // ?q=... pre-fills the search box
        const query = new URLSearchParams(window.location.search).get('q');
        if (query) {
            dataTable.search(query);
            const input = document.querySelector('.datatable-input');
            if (input) {
                input.value = query;
            }
        }
    }

    // Clicking a table row toggles its checkbox (.row-checkbox)
    document.querySelectorAll('#datatablesSimple tbody tr').forEach(row => {
        row.addEventListener('click', event => {
            if (event.target.tagName.toLowerCase() === 'input') {
                return;
            }
            const checkbox = row.querySelector('.row-checkbox');
            if (checkbox) {
                checkbox.checked = !checkbox.checked;
            }
        });
    });
});
