document.addEventListener('DOMContentLoaded', () => {
  if (typeof Chart === 'undefined') return;

  const revCanvas = document.getElementById('monthlyRevenueChart');
  if (revCanvas) {
    const months = JSON.parse(revCanvas.dataset.months || '[]');
    const billed = JSON.parse(revCanvas.dataset.billed || '[]');
    const collected = JSON.parse(revCanvas.dataset.collected || '[]');
    const expenses = JSON.parse(revCanvas.dataset.expenses || '[]');

    new Chart(revCanvas, {
      type: 'bar',
      data: {
        labels: months,
        datasets: [
          { label: 'Billed', data: billed, backgroundColor: '#2563eb', borderRadius: 6 },
          { label: 'Collected', data: collected, backgroundColor: '#10b981', borderRadius: 6 },
          { label: 'Expenses', data: expenses, backgroundColor: '#f59e0b', borderRadius: 6 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: 'top' } },
        scales: { y: { beginAtZero: true, grid: { color: '#f1f5f9' } }, x: { grid: { display: false } } },
      },
    });
  }

  const statusCanvas = document.getElementById('paymentStatusChart');
  if (statusCanvas) {
    const labels = JSON.parse(statusCanvas.dataset.labels || '[]');
    const values = JSON.parse(statusCanvas.dataset.values || '[]');
    new Chart(statusCanvas, {
      type: 'doughnut',
      data: {
        labels,
        datasets: [{
          data: values,
          backgroundColor: ['#10b981', '#2563eb', '#0ea5e9', '#ef4444', '#f59e0b', '#94a3b8'],
          borderWidth: 2,
          borderColor: '#ffffff',
        }],
      },
      options: { responsive: true, maintainAspectRatio: false, cutout: '66%', plugins: { legend: { position: 'bottom' } } },
    });
  }

  const weekCanvas = document.getElementById('weeklyRevenueChart');
  if (weekCanvas) {
    new Chart(weekCanvas, {
      type: 'line',
      data: {
        labels: JSON.parse(weekCanvas.dataset.labels || '[]'),
        datasets: [
          {
            label: 'Weekly Billed',
            data: JSON.parse(weekCanvas.dataset.billed || '[]'),
            borderColor: '#2563eb',
            backgroundColor: 'rgba(37, 99, 235, 0.12)',
            fill: true,
            tension: 0.35,
          },
          {
            label: 'Weekly Collected',
            data: JSON.parse(weekCanvas.dataset.collected || '[]'),
            borderColor: '#10b981',
            tension: 0.35,
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false, scales: { y: { beginAtZero: true } } },
    });
  }

  const custCanvas = document.getElementById('customerGrowthChart');
  if (custCanvas) {
    new Chart(custCanvas, {
      type: 'bar',
      data: {
        labels: JSON.parse(custCanvas.dataset.labels || '[]'),
        datasets: [
          {
            label: 'Total Customers',
            data: JSON.parse(custCanvas.dataset.total || '[]'),
            type: 'line',
            borderColor: '#0ea5e9',
            tension: 0.3,
          },
          {
            label: 'New Customers',
            data: JSON.parse(custCanvas.dataset.new || '[]'),
            backgroundColor: '#2563eb',
            borderRadius: 6,
          },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false, scales: { y: { beginAtZero: true } } },
    });
  }

  // Expenses page charts
  const expCatCanvas = document.getElementById('expenseCategoryChart');
  if (expCatCanvas) {
    new Chart(expCatCanvas, {
      type: 'doughnut',
      data: {
        labels: JSON.parse(expCatCanvas.dataset.labels || '[]'),
        datasets: [{
          data: JSON.parse(expCatCanvas.dataset.values || '[]'),
          backgroundColor: ['#2563eb', '#0ea5e9', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#64748b'],
        }],
      },
      options: { responsive: true, maintainAspectRatio: false, cutout: '60%', plugins: { legend: { position: 'bottom' } } },
    });
  }

  const incExpCanvas = document.getElementById('incomeVsExpenseChart');
  if (incExpCanvas) {
    new Chart(incExpCanvas, {
      type: 'bar',
      data: {
        labels: JSON.parse(incExpCanvas.dataset.months || '[]'),
        datasets: [
          { label: 'Collected Income', data: JSON.parse(incExpCanvas.dataset.income || '[]'), backgroundColor: '#10b981', borderRadius: 6 },
          { label: 'Expenses', data: JSON.parse(incExpCanvas.dataset.expense || '[]'), backgroundColor: '#ef4444', borderRadius: 6 },
        ],
      },
      options: { responsive: true, maintainAspectRatio: false, scales: { y: { beginAtZero: true } } },
    });
  }
});
