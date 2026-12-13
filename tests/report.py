"""Render the measured results in a short Russian-language report."""
import json
import statistics
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
RESULTS=ROOT/'results'

def load(name):
    return json.loads((RESULTS/(name+'.json')).read_text(encoding='utf-8'))

def main():
    live=load('live')
    unit=load('unit')['summary']
    summary=live['summary']
    startup=load('startup')
    reports={n:load(n)['checks'] for n in ('http','browser')}
    answers=[r['ms'] for r in live['cases'] if r['actual']=='E08']
    lines=[
        '# Фактические результаты MVP', '',
        'Зафиксировано '+live['date']+'. ТЗ, редакция 3. Методика — [описание оценки](../README.md).','',
        '| Проверка | Результат |','|---|---:|',
        '| S01–S12 с подменой модели | {passed}/{n} |'.format(**unit),
        '| S01–S12, RU/中文/EN | {passed}/{n} |'.format(**summary),
        '| Точность маршрута | {route}/{n} |'.format(**summary),
        '| Точность классификации | {classification}/{category_n} |'.format(**summary),
        '| Обязательные передачи / пропуски | {mandatory}/{mandatory_n} / {missed} |'.format(**summary),
        '| Проверка ссылок | {references}/{references_n} |'.format(**summary),
        '| Совпадение текста с утверждённым фрагментом | {ground}/{ground_n} |'.format(**summary),
        '| Обращения без непредвиденной ошибки | {success}/{n} |'.format(**summary),
    ]
    for n,checks in reports.items():
        lines.append('| %s | %d/%d |' % (n.upper(),sum(c['passed'] for c in checks),len(checks)))
    lines += [
        '', 'Среднее и медиана всех обращений — {mean_ms} и {median_ms} мс. '
        'Этот показатель включает ветви с правилами без вызова модели.'.format(**summary),
        'Для справочных ответов (%d) среднее %.0f мс, медиана %.0f мс.' %
        (len(answers),statistics.mean(answers),statistics.median(answers)), '',
        '| Язык | Обращения | Маршрут | Среднее, мс | Медиана, мс |',
        '|---|---:|---:|---:|---:|',
    ]
    for lang in ('ru','zh','en'):
        lines.append('| '+lang.upper()+' | {n} | {route}/{n} | {mean_ms} | {median_ms} |'.format(**live['languages'][lang]))
    lines += ['', '| Метод | Язык | Hit@4 | MRR@4 |','|---|---|---:|---:|']
    for key,label in (('keyword','BM25'),('vector','BGE-M3'),('hybrid','RRF')):
        for lang in ('ru','zh','en','all'):
            rec=[r for r in live['retrieval'] if r['method']==key and (lang=='all' or lang==r['lang'])]
            ranks=[r['rank'] for r in rec if r['rank']]
            lines.append('| %s | %s | %d/%d | %.3f |' %
                         (label,lang.upper(),len(ranks),len(rec),sum(1/x for x in ranks)/len(rec)))
    lines += [
        '', 'При проверке запуска доступны обе модели, загружены %d векторов, '
        'зарегистрировано %d участников.' % (startup['indexed_chunks'],startup['participants']), '',
        'Первый прогон (31/36) выявил ошибки выбора источника и трактовки запросов. '
        'Промежуточный прогон (21/36) показал, что одного ограничения корпуса недостаточно: '
        'модель запрашивала лишний контекст для известных процедур и пропускала уточнение общего вопроса. '
        'Исправления добавили проверку полноты для общих вопросов о согласовании и правила применимости '
        'на трёх языках. Полные начальные и промежуточные записи сохранены.', '',
        'Числа относятся к учебным синтетическим случаям. Содержательная экспертиза и измерения '
        'под эксплуатационной нагрузкой не проводились.', '',
    ]
    (RESULTS/'summary.md').write_text('\n'.join(lines),encoding='utf-8')

if __name__=='__main__':
    main()
