# Разбор случая Band 5.5 → 7.0

Источник — https://www.youtube.com/watch?v=unK042bE1P0 . В названии указан Band 5.5. В комментарии преподавателя после интервью назван диапазон 5.5–6.0, главным ограничением названы частые паузы. В повторной проверке текущая модель поставила 7.0. Первоначальный пилот с Flash поставил 6.5.

## Проверка входа до изменений кода

Исходный вход оценщика из сохранённого пилота содержит 18 ответов: 11 в Part 1, 1 в Part 2, 6 в Part 3. Хеш текста входа SHA-256 — `1b86fe55f39072b917091e42e24b9ff662effdd8e46f159c51ac8a1f0a0cd06e`. Ниже приведён точный текст пользовательского сообщения, сформированный `_user_message` для этой записи. Системный промпт загружался отдельно из `app/services/prompts/examiner_prompt.md`. Публикуемый балл и комментарий преподавателя не входили в это сообщение.

В исходной машинной расшифровке 1070 слов; 124 вхождений uh/um/erm/er/ah/hmm и 11 соседних повторов одного слова. Сохранились, например, ложный старт «I I couldn't I continued» и ошибки формы глагола в других ответах. Альтернативная машинная расшифровка того же видео содержит 1062 слов, 120 таких филлеров и 11 соседних повторов. Это показывает, что филлеры и повторы не были полностью удалены, но обе версии отличаются. Без проверенной человеком расшифровки нельзя достоверно оценить пропущенные филлеры и автоматически исправленную грамматику.

Исходное извлечение перечислило 14 интервалов пауз, второе — 8. В исходном входе нет времён начала и конца каждого ответа и нет временной метки каждого слова. Одна исходная пауза Part 2 попадает за пределы Part 2. Поэтому точный темп речи и число пауз >1 или >2 секунд по этому входу вычислить нельзя. Оценщик видел только пересказ звука и список интервалов, а не аудиофайл.

## Точный вход модели

```text
Exam scope: Full test, Parts 1–3
Number of answers: 18

Question 1: Part 1: Have you had any achievements recently?
Answer 1 transcript:
Uh I was able to get a job uh back in April and uh I I couldn't I continued to work for a very long time, but uh was able to make some money.
Answer 1 metrics: {"audio_observations": "Речь сопровождается паузами и самоисправлениями; на фразе «I continued to work» (0:31) ритм прерывается хезитацией, нисходящий тон в конце фразы звучит естественно.", "pause_intervals": [[28.8, 30.2], [34.1, 35.6]]}

Question 2: Part 1: How do you feel when you receive praise?
Answer 2 transcript:
I feel kind of embarrassed because like I'm not good with uh taking praises.
Answer 2 metrics: {"audio_observations": "Плавный темп без значительных сбоев; интонация в слове «embarrassed» (0:43) передает легкую неуверенность, фразовое ударение расставлено четко.", "pause_intervals": []}

Question 3: Part 1: When was the last time that you praised someone?
Answer 3 transcript:
Uh last time was um I have this one friend, uh he he lives in town. He lives close to me, and we were hanging out, and we uh played a round of chess, and he beat me in the game, and uh I was surprised, and I gave him a praise that he was really good at chess.
Answer 3 metrics: {"audio_observations": "В начале ответа («last time was um», 0:54–0:57) наблюдается замедление темпа и поиск слов, далее повествовательная интонация становится более связной и естественной.", "pause_intervals": [[54.8, 56.6]]}

Question 4: Part 1: Do you think that parents should often praise their children?
Answer 4 transcript:
Uh yes, it's I think it's very important to praise their children so that they can improve on positive things like um their learning skills.
Answer 4 metrics: {"audio_observations": "Уверенное логическое ударение на «very important» (1:22) и «improve» (1:26), ровный ритмический рисунок.", "pause_intervals": []}

Question 5: Part 1: Have you ever been praised by a teacher?
Answer 5 transcript:
Teacher. Um It was a very long time ago when I was in When I was a freshman in college. Uh my professor uh praised me for carrying a hard copy of a dictionary. Uh I study Japanese, by the way. And it was a Japanese dictionary, and uh I was praised for carrying around the basic uh necessity um to for studying.
Answer 5 metrics: {"audio_observations": "Присутствуют повторы и заминки («when I was in / When I was a freshman», 1:41), но артикуляция остается разборчивой, а интонационное членение фраз понятным.", "pause_intervals": [[137.6, 139.4]]}

Question 6: Part 1: Let's talk about being busy. Are you often busy?
Answer 6 transcript:
No, I'm not really busy these days uh except I am uh currently actively looking for a job, but um that is basically uh done at home. So uh I don't go outside often, but um I just uh guess I'm busy mentally.
Answer 6 metrics: {"audio_observations": "Частое использование заполнителей пауз («uh», «um»), однако на финальной части «busy mentally» (2:32) падение тона оформлено четко.", "pause_intervals": [[222.8, 224.2]]}

Question 7: Part 1: Are you busier now than you were as a child?
Answer 7 transcript:
No, I was very busy as a child because I was forced to go to uh tutoring classes, and um I was forced to do many activities like um I was sent to um a speech tutor, too. And um I also learned to play the piano. I was I learned to um do taekwondo, too. Yeah, so it was a It was busy childhood.
Answer 7 metrics: {"audio_observations": "Перечислительная интонация с восходящими тонами перед союзами («piano», 3:02); темп речи умеренный, дикция ясная.", "pause_intervals": [[249.6, 251.5]]}

Question 8: Part 1: Do you like being busy?
Answer 8 transcript:
Mmm. I I mean I like being busy uh in that it keeps me occupied, and I can spend um The time goes really fast, so that gives me the sense of um productivity, so uh I guess I like being busy, but um uh what I don't like about being busy is I sometimes get stressed, and I guess that's the thing.
Answer 8 metrics: {"audio_observations": "Вводная часть ответа сопровождается раздумьем («Mmm. I I mean», 3:14–3:17); далее ритм стабилизируется, ключевые слова («occupied», «productivity») выделены корректным ударением.", "pause_intervals": [[314.1, 316.0], [324.6, 326.2]]}

Question 9: Part 1: Do you think you're a patient person?
Answer 9 transcript:
Um I think I'm fairly patient because I have once worked at a day care center, and um people are usually get annoyed by those children, as I heard, but uh I was able to get along with them. I had very I had fun with them very much.
Answer 9 metrics: {"audio_observations": "Речь звучит плавно; грамматическая заминка на «usually get annoyed» (3:59) не нарушает общей разборчивости и интонационного контура.", "pause_intervals": [[349.8, 351.4]]}

Question 10: Part 1: What is it that makes you feel impatient?
Answer 10 transcript:
Impatient? Um Sometimes I I have a dog at home. His name is Coco, and sometimes he barks at night, and I try not to be be involved uh in um training because my sister is in charge most of the time. So, mm I try to just uh ignore his barking, but uh sometimes it's uh kind of irritating.
Answer 10 metrics: {"audio_observations": "Переспрос «Impatient?» (4:16) с естественным восходящим тоном. В основной части ответа сохраняется плавный повествовательный ритм с ударением на «irritating» (4:45).", "pause_intervals": [[418.8, 420.2]]}

Question 11: Part 1: How do you feel when you have to do something for a long time?
Answer 11 transcript:
Uh for a long time, like studying or getting in Um I've been studying for a very long time. I have graduated after eight eight years, I I think. Uh that's including my um military duty, but um I was in college for eight years, and um it felt really long, but um I really enjoyed studying. I enjoyed studying Japanese, but uh I enjoyed studying English, also.
Answer 11 metrics: {"audio_observations": "Кандидат уточняет значение вопроса вслух (4:52), после чего выстраивает монолог с ровной интонацией и четким завершением на «also» (5:29).", "pause_intervals": [[496.2, 498.0]]}

Question 12: Part 2: Describe a person from a different cultural background with whom you enjoy spending time. You should say: who he/she is, where he/she is from, where/how you knew him/her, and explain how you feel about him/her.
Answer 12 transcript:
Uh Okay, uh so the question was um to describe a person from a different cultural background, and I have a perfect example. Uh that is my girlfriend. Uh she is from the Philippines, and we've known for like six or seven years before we started dating. Uh we uh met uh online on a language exchange app, and I proposed to go uh I proposed that we go out, and um I met her first time uh one or two years ago. We're nearing the two years anniversary. And um I really feel happy and uh loved around her, but at the same time, we have some difficulties understanding each other because uh we have uh cultural differences. Uh for example, I had a hard time understanding um pairing chicken with rice. It's apparently very common in the Philippines, but uh it's very frowned upon in Korea, as you know. Um so uh those small differences can uh sometimes uh cause problems, I guess, but uh we've been um trying to make it work, and we uh I think we are very happy together right now.
Answer 12 metrics: {"audio_observations": "Длинный связный монолог; темп речи стабильный, фразовые ударения хорошо поддерживают повествование («perfect example», 6:08; «frowned upon», 7:09). Небольшой смешок на 7:06 добавляет естественности интонации.", "pause_intervals": [[635.8, 637.2]]}

Question 13: Part 3: Do you think it's easy to meet people from different cultural backgrounds in your country?
Answer 13 transcript:
Uh I mean if um you're looking actively for someone from uh other another country, I mean can be easy nowadays because uh K-pop is uh very popular these days, but um I don't think it's common to meet um people from other countries like uh in everyday life. Um Because uh I I have been uh I study Japanese and uh studied English, too, and there are usually many exchange students, right? But um I couldn't uh talk to them um in person very much uh because they tend to um flock together. They just tend to I know the uh their own people.
Answer 13 metrics: {"audio_observations": "Присутствуют трудности с подбором лексики в конце ответа («flock together», 8:38; «their own people», 8:42), что вызывает сбивчивый ритм и неоднократные запинки.", "pause_intervals": [[799.4, 801.0], [813.8, 816.5]]}

Question 14: Part 3: What do people from different cultural backgrounds usually talk about with each other?
Answer 14 transcript:
Mm I think it's mostly language at first. They uh ask what language uh do you speak or what language are you studying, something like that. And then they um move on to uh deeper uh topics like um what is it like to be a foreigner in Korea, and um what uh difficulties did you have living in Korea, living in other countries, something like that.
Answer 14 metrics: {"audio_observations": "Четкая градация мыслей («at first», 8:56; «and then», 9:06); нисходящие терминальные тона в вопросительных конструкциях внутри косвенной речи оформлены правильно.", "pause_intervals": []}

Question 15: Part 3: Do you think it's good to live in a multicultural society?
Answer 15 transcript:
Uh I think it would be fun to uh experience um many cultures uh at the same time, but I believe it has some difficulty, too. It has some difficulties, too.
Answer 15 metrics: {"audio_observations": "Краткий ответ с коррекцией формы («difficulty» на «difficulties», 9:48); интонация контраста передана союзом «but» (9:45).", "pause_intervals": []}

Question 16: Part 3: What are the advantages of being friends with people from different backgrounds? Cultural specifically.
Answer 16 transcript:
Uh I think we can um expand our view in terms of culture, like we can we can understand each other we can understand people better, and uh we um come to understand why this people wait, why this person made that choice and things like that based on the cultural understanding.
Answer 16 metrics: {"audio_observations": "Самоисправление («why this people wait, why this person made that choice», 10:19–10:24) с сохранением внятного произношения и понятной мысли.", "pause_intervals": []}

Question 17: Part 3: Why do people choose to travel or to live abroad?
Answer 17 transcript:
Uh I believe it is mostly for language acquisition. Um It is much easier to learn um English or other languages uh when you're exposed frequently to that language. So, uh I think the main reason is in uh language.
Answer 17 metrics: {"audio_observations": "Четкое произношение сложного термина «language acquisition» (10:40) с правильным ударением, темп речи ровный и уверенный.", "pause_intervals": []}

Question 18: Part 3: What are the benefits of living in a different country?
Answer 18 transcript:
Mm I I guess uh I'm repeating the the same thing, but uh I I guess they can expand their view, they can understand people better, um they can acquire some uh other languages, and they meet new people, and that's a fun part, too.
Answer 18 metrics: {"audio_observations": "Перечисление аргументов оформлено серией восходящих тонов («expand their view», «understand people better»), завершение звучит доброжелательно и завершенно («that's a fun part, too», 11:27).", "pause_intervals": []}

Whole part metrics: {"duration_sec": null, "word_count": null, "words_per_minute": null, "hesitation_events": null, "hesitations_per_minute": null, "per_answer": [{"audio_observations": "Речь сопровождается паузами и самоисправлениями; на фразе «I continued to work» (0:31) ритм прерывается хезитацией, нисходящий тон в конце фразы звучит естественно.", "pause_intervals": [[28.8, 30.2], [34.1, 35.6]]}, {"audio_observations": "Плавный темп без значительных сбоев; интонация в слове «embarrassed» (0:43) передает легкую неуверенность, фразовое ударение расставлено четко.", "pause_intervals": []}, {"audio_observations": "В начале ответа («last time was um», 0:54–0:57) наблюдается замедление темпа и поиск слов, далее повествовательная интонация становится более связной и естественной.", "pause_intervals": [[54.8, 56.6]]}, {"audio_observations": "Уверенное логическое ударение на «very important» (1:22) и «improve» (1:26), ровный ритмический рисунок.", "pause_intervals": []}, {"audio_observations": "Присутствуют повторы и заминки («when I was in / When I was a freshman», 1:41), но артикуляция остается разборчивой, а интонационное членение фраз понятным.", "pause_intervals": [[137.6, 139.4]]}, {"audio_observations": "Частое использование заполнителей пауз («uh», «um»), однако на финальной части «busy mentally» (2:32) падение тона оформлено четко.", "pause_intervals": [[222.8, 224.2]]}, {"audio_observations": "Перечислительная интонация с восходящими тонами перед союзами («piano», 3:02); темп речи умеренный, дикция ясная.", "pause_intervals": [[249.6, 251.5]]}, {"audio_observations": "Вводная часть ответа сопровождается раздумьем («Mmm. I I mean», 3:14–3:17); далее ритм стабилизируется, ключевые слова («occupied», «productivity») выделены корректным ударением.", "pause_intervals": [[314.1, 316.0], [324.6, 326.2]]}, {"audio_observations": "Речь звучит плавно; грамматическая заминка на «usually get annoyed» (3:59) не нарушает общей разборчивости и интонационного контура.", "pause_intervals": [[349.8, 351.4]]}, {"audio_observations": "Переспрос «Impatient?» (4:16) с естественным восходящим тоном. В основной части ответа сохраняется плавный повествовательный ритм с ударением на «irritating» (4:45).", "pause_intervals": [[418.8, 420.2]]}, {"audio_observations": "Кандидат уточняет значение вопроса вслух (4:52), после чего выстраивает монолог с ровной интонацией и четким завершением на «also» (5:29).", "pause_intervals": [[496.2, 498.0]]}, {"audio_observations": "Длинный связный монолог; темп речи стабильный, фразовые ударения хорошо поддерживают повествование («perfect example», 6:08; «frowned upon», 7:09). Небольшой смешок на 7:06 добавляет естественности интонации.", "pause_intervals": [[635.8, 637.2]]}, {"audio_observations": "Присутствуют трудности с подбором лексики в конце ответа («flock together», 8:38; «their own people», 8:42), что вызывает сбивчивый ритм и неоднократные запинки.", "pause_intervals": [[799.4, 801.0], [813.8, 816.5]]}, {"audio_observations": "Четкая градация мыслей («at first», 8:56; «and then», 9:06); нисходящие терминальные тона в вопросительных конструкциях внутри косвенной речи оформлены правильно.", "pause_intervals": []}, {"audio_observations": "Краткий ответ с коррекцией формы («difficulty» на «difficulties», 9:48); интонация контраста передана союзом «but» (9:45).", "pause_intervals": []}, {"audio_observations": "Самоисправление («why this people wait, why this person made that choice», 10:19–10:24) с сохранением внятного произношения и понятной мысли.", "pause_intervals": []}, {"audio_observations": "Четкое произношение сложного термина «language acquisition» (10:40) с правильным ударением, темп речи ровный и уверенный.", "pause_intervals": []}, {"audio_observations": "Перечисление аргументов оформлено серией восходящих тонов («expand their view», «understand people better»), завершение звучит доброжелательно и завершенно («that's a fun part, too», 11:27).", "pause_intervals": []}]}
```
