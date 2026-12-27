# Trích dẫn cho app Lịch Ghi Nhớ

GitHub Actions đọc các nguồn trong `sources.yaml`, lọc, rồi ghi ra một file JSON để app tải về.

**Cách chạy:** vào **Actions**, chọn **Update quotes**, bấm **Run workflow**. Mất khoảng một phút. App tự nhận câu mới trong vòng 7 ngày.

Muốn tự chạy ngày 1 hằng tháng thì bỏ dấu `#` ở hai dòng `schedule` trong `.github/workflows/update-quotes.yml`.

```
sources.yaml  ->  build_quotes.py  ->  public/v1/quotes.json  ->  GitHub Pages  ->  app
```

## Bạn sửa những file nào

| File | Để làm gì |
|---|---|
| `sources.yaml` | Thêm, tắt, hoặc bật nguồn. Đầu file có giải thích từng dòng, cuối file có mẫu |
| `lists/my-quotes.txt` | Câu bạn tự gõ, mỗi dòng một câu: `câu \| tác giả` |
| `lists/block-quotes.txt` | Câu muốn bỏ khỏi app, mỗi dòng chép nguyên một câu |
| `lists/block-words-vi.txt`, `lists/block-words-en.txt` | Từ cấm. Câu chứa từ này bị bỏ |

Sửa ngay trên trang GitHub: mở file, bấm hình cây bút, sửa, bấm **Commit changes**.

Sửa xong thì chạy lại như trên để áp dụng.

## Kết quả nằm ở đâu

| File | Nội dung |
|---|---|
| `public/v1/quotes.json` | File app tải về. Lịch sử commit giữ lại bản của từng lần chạy |
| `report.md` | Lần chạy gần nhất: mỗi nguồn đọc được bao nhiêu câu, bỏ câu nào vì sao, câu nào mới |
| `cache/` | Những gì đã đọc, để lần sau không phải tải lại. Không cần sửa |

## Thêm một nguồn

1. Xem trang đó có cho dùng lại nội dung không (Điều khoản sử dụng, hoặc giấy phép như CC BY, CC0). Không có thì xin phép trước.
2. Chép một khối mẫu ở cuối `sources.yaml`:
   - địa chỉ trả về JSON thì dùng `type: json`, ghi tên trường chứa câu và tác giả;
   - trang web thì dùng `type: html`, ghi class của khung, câu và tác giả. Xem class bằng Chrome: bấm chuột phải vào câu, chọn **Inspect**.
3. Điền `license`. Để trống thì nguồn bị bỏ qua.
4. Bấm **Run workflow**, rồi xem `report.md`.

Trang không cho robot đọc (`robots.txt`), hoặc chỉ hiện nội dung bằng JavaScript, thì không lấy được.

## Câu bị bỏ khi nào

- Tác giả mất chưa quá 70 năm, hoặc không tra được trên Wikidata (`author_check: false` thì bỏ qua bước này).
- Chính khách sinh từ năm 1850, trừ những người ghi ở `allow_authors`.
- Ngắn hơn 15 hoặc dài hơn 200 ký tự, có từ cấm, trùng câu khác, không đúng ngôn ngữ.

## Khi có lỗi

Nguồn bị lỗi thì giữ câu của lần trước, các nguồn khác vẫn cập nhật. Lần chạy được đánh dấu đỏ và GitHub gửi email.

## Chạy trên máy

```
pip install -r requirements.txt
python -m unittest
python build_quotes.py
```

Wikimedia chỉ cho 10 lượt gọi mỗi phút nếu không biết ai đang gọi. Đặt biến `QUOTES_CONTACT` là một địa chỉ web thì được 200 lượt.

## Giấy phép

Các câu lấy từ Wikiquote phát hành theo [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/deed.vi). Nguồn của từng câu nằm ở `sourceId`.
