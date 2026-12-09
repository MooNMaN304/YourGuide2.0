-- Склейка дубля: «Выставка Падал снег» (VK) + «Открытие персональной выставки
-- Павла Бессонова» (сайт). Одна дата, один Дом музыки, один автор.
-- Оставляем «Падал снег»: у него диапазон дат 10.12 — 19.01.
UPDATE event_sources
   SET event_id = '7614a6690a6f4986a16bc4b279f57487'
 WHERE event_id = '8bb320f96ada4befb6aa01f2e7c9eb22'
   AND raw_item_id NOT IN (
       SELECT raw_item_id FROM event_sources
        WHERE event_id = '7614a6690a6f4986a16bc4b279f57487'
   );

UPDATE event SET status = 'REJECTED' WHERE id = '8bb320f96ada4befb6aa01f2e7c9eb22';

SELECT substr(title, 1, 40) AS title, status, date(starts_at) AS day, date(ends_at) AS till
  FROM event
 WHERE id IN ('7614a6690a6f4986a16bc4b279f57487', '8bb320f96ada4befb6aa01f2e7c9eb22');
