// The page says how old it is, and each day of a line says what happened that day.
var checked = document.querySelector('.checked');

function sayAge() {
  var seconds = Math.max(0, Math.round(Date.now() / 1000 - checked.dataset.at));
  var minutes = Math.round(seconds / 60);
  var late = minutes >= 5;
  var text = late ? checked.dataset.late : seconds < 60 ? checked.dataset.seconds : checked.dataset.minutes;
  checked.textContent = text.replace('{n}', seconds < 60 ? seconds : minutes);
  checked.classList.toggle('late', late);
}
if (checked) {
  sayAge();
  setInterval(sayAge, 1000);
}

var tip = document.createElement('div');
tip.className = 'tip';
tip.setAttribute('role', 'status');

function hide() {
  var here = document.querySelector('.here');
  if (here) here.classList.remove('here');
  tip.remove();
}

function show(line, days, index) {
  hide();
  var day = days[index];
  var date = new Date(line.dataset.last + 'T12:00:00');
  date.setDate(date.getDate() - (days.length - 1 - index));
  var what = document.createElement('strong');
  what.textContent = day.dataset.tip || document.body.dataset[day.className === 'none' ? 'none' : 'fine'];
  tip.textContent = '';
  tip.append(what, date.toLocaleDateString(document.documentElement.lang, {weekday: 'long', day: 'numeric', month: 'long'}));
  document.body.append(tip);
  day.classList.add('here');
  var box = day.getBoundingClientRect();
  var left = box.left + box.width / 2 - tip.offsetWidth / 2;
  tip.style.left = Math.max(8, Math.min(document.documentElement.clientWidth - tip.offsetWidth - 8, left)) + 'px';
  tip.style.top = box.top + window.pageYOffset - tip.offsetHeight - 10 + 'px';
}

document.querySelectorAll('.days').forEach(function (line) {
  var days = Array.from(line.children);
  var last = days.length - 1;
  var index = last;

  function go(wanted) {
    index = wanted;
    show(line, days, index);
  }

  ['pointermove', 'pointerdown'].forEach(function (name) {
    line.addEventListener(name, function (event) {
      if (days.indexOf(event.target) >= 0) go(days.indexOf(event.target));
    });
  });
  line.addEventListener('pointerleave', hide);
  line.addEventListener('blur', hide);
  line.addEventListener('focus', function () {
    if (!document.querySelector('.here')) go(last);
  });
  line.addEventListener('keydown', function (event) {
    var first = 0;
    while (first < last && !days[first].offsetWidth) first++; // a phone only shows the last days
    var wanted = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: first, End: last}[event.key];
    if (wanted === undefined) return;
    event.preventDefault();
    go(Math.max(first, Math.min(last, wanted)));
  });
});
