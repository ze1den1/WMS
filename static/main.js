document.addEventListener('DOMContentLoaded', function() {
    const fadeElements = document.querySelectorAll('.feature, .capability-card');
    fadeElements.forEach(el => {
        el.style.opacity = '0';
        el.style.transform = 'translateY(20px)';
    });

    setTimeout(() => {
        fadeElements.forEach((el, index) => {
            setTimeout(() => {
                el.style.transition = 'opacity 0.5s ease, transform 0.5s ease';
                el.style.opacity = '1';
                el.style.transform = 'translateY(0)';
            }, index * 100);
        });
    }, 300);

    const deleteButtons = document.querySelectorAll('.btn-danger');
    deleteButtons.forEach(button => {
        button.addEventListener('click', function(e) {
            if (!confirm('Вы уверены, что хотите выполнить это действие?')) {
                e.preventDefault();
            }
        });
    });

    function updateCellLoad() {
        const loadElements = document.querySelectorAll('.cell-load');
        loadElements.forEach(el => {
            const load = parseInt(el.dataset.load);
            if (load > 80) {
                el.style.backgroundColor = 'var(--color-danger)';
            } else if (load > 50) {
                el.style.backgroundColor = 'var(--color-accent)';
            } else {
                el.style.backgroundColor = 'var(--color-secondary)';
            }
        });
    }

    updateCellLoad();

    const searchInputs = document.querySelectorAll('.table-search');
    searchInputs.forEach(input => {
        input.addEventListener('input', function() {
            const searchTerm = this.value.toLowerCase();
            const table = this.closest('.table-container').querySelector('.table');
            const rows = table.querySelectorAll('tbody tr');

            rows.forEach(row => {
                const text = row.textContent.toLowerCase();
                row.style.display = text.includes(searchTerm) ? '' : 'none';
            });
        });
    });
});