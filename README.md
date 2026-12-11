# Flickr 相簿下載器

Windows 桌面工具，可將公開 Flickr 相簿的照片整批儲存到電腦。預設下載 Flickr 標示為 **Original** 的版本，清單會顯示每張照片的檔案版本、像素尺寸與下載結果。

## 下載與使用

1. 在 GitHub 開啟 [FlickrAlbumDownloader.exe](./FlickrAlbumDownloader.exe)，按 **Download raw file** 下載，再雙擊執行。此版本適用於 64 位元 Windows，已內含 Python。大型相簿需要電腦上裝有 Microsoft Edge 或 Google Chrome 才能捲動載入完整清單。
2. 貼上公開相簿網址，按 **讀取相簿**。清單標題會顯示已列出的張數和相簿總數，例如 `209 / 209 張`。若兩個數字不同，可以再讀取一次。
3. 選擇儲存位置，按 **下載全部**。只想下載部分照片時，可用 Ctrl 或 Shift 多選，再按 **下載選取**。
4. 開啟儲存位置下以相簿編號命名的資料夾。預設路徑為 `%USERPROFILE%\Downloads\Flickr\相簿編號\`。檔名包含照片編號、標題和版本，例如 `55685763667_4X3A9313_Original.jpg`。

## 放到最大時，可以存到原圖嗎？

Flickr 的放大檢視可以載入多種展示尺寸。以範例相簿的第一張照片「4X3A9313」為例，實測放大後載入的最大展示圖是 4096 × 6144；同一張照片的 Original JPEG 是 4480 × 6720。程式會從對應尺寸頁的下載連結儲存檔案。[查看這張照片的 Original 尺寸頁](https://www.flickr.com/photos/96214039@N04/55685763667/sizes/o/)

如果你也想保存沒有 Original 的照片，請勾選 **沒有 Original 時，下載可用的最大尺寸**。工具會依像素面積選擇版本，檔名會標示實際尺寸代號。若 Flickr 未提供所選版本的下載連結，該張會顯示「略過」。

## 下載狀態

| 畫面顯示 | 如何處理 |
| --- | --- |
| 下載時確認 | 程式會在輪到該張照片時讀取尺寸。 |
| 已存在 | 目標資料夾已有同名且非空的檔案，工具會跳過。 |
| 待重試，Flickr 限流 | 本次批次下載已停止。稍後可使用相同儲存位置重新下載。 |
| 失敗 | 清單會顯示該張照片的錯誤。可選取該列再試一次。 |

按 **停止** 會保留已完成的檔案。下次選擇同一資料夾即可繼續處理其餘照片。

## 從原始碼執行

在 Windows 安裝含 Tkinter 的 Python 3.11 後，在專案資料夾執行下列命令。背景瀏覽器使用 `websockets` 連線，已測試的版本是 11.0.3。

```powershell
py -3.11 -m pip install websockets==11.0.3
py -3.11 FlickrAlbum.pyw
```

圖形介面位於 [FlickrAlbum.pyw](./FlickrAlbum.pyw)，相簿解析、尺寸選擇和檔案下載位於 [flickr_album.py](./flickr_album.py)。
