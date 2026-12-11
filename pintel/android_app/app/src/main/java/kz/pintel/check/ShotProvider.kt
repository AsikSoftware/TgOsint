package kz.pintel.check

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import java.io.File
import java.io.FileNotFoundException

/**
 * Снимок со штатной камеры для шага «камера» на странице теста (запасной путь, когда
 * автотесты не отработали). Страница открывает камеру через `<input capture>`; встроенный
 * браузер отдаёт это нам (`onShowFileChooser`), мы запускаем камеру телефона и даём ей
 * писать в файл в нашем кэше через этот провайдер — ни разрешений на хранилище, ни снимка
 * в галерее клиента. Провайдер закрыт для других приложений; камера получает доступ к
 * одному файлу разовым правом вместе с намерением.
 */
class ShotProvider : ContentProvider() {
    override fun onCreate(): Boolean = true

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val f = file(context!!, uri) ?: throw FileNotFoundException(uri.toString())
        val m = if (mode.contains("w"))
            ParcelFileDescriptor.MODE_READ_WRITE or ParcelFileDescriptor.MODE_CREATE or ParcelFileDescriptor.MODE_TRUNCATE
        else ParcelFileDescriptor.MODE_READ_ONLY
        return ParcelFileDescriptor.open(f, m)
    }

    override fun getType(uri: Uri): String = "image/jpeg"

    override fun query(uri: Uri, projection: Array<String>?, selection: String?,
                       selectionArgs: Array<String>?, sortOrder: String?): Cursor {
        val cols = projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        val c = MatrixCursor(cols)
        val f = file(context!!, uri)
        if (f != null && f.exists()) {
            c.addRow(cols.map {
                when (it) {
                    OpenableColumns.DISPLAY_NAME -> f.name
                    OpenableColumns.SIZE -> f.length()
                    else -> null
                }
            }.toTypedArray())
        }
        return c
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<String>?): Int = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<String>?): Int = 0

    companion object {
        const val AUTHORITY = "kz.pintel.check.shots"

        private fun dir(ctx: Context): File = File(ctx.cacheDir, "shots").also { it.mkdirs() }

        /** Новый пустой файл под снимок; прошлые снимки стираем. → его content://-адрес. */
        fun fresh(ctx: Context): Uri {
            val d = dir(ctx)
            d.listFiles()?.forEach { it.delete() }
            val name = "shot_${System.currentTimeMillis()}.jpg"
            File(d, name).createNewFile()
            return Uri.parse("content://$AUTHORITY/$name")
        }

        fun file(ctx: Context, uri: Uri): File? {
            if (uri.authority != AUTHORITY) return null
            val name = uri.lastPathSegment ?: return null
            if (name.contains('/') || name.contains("..")) return null
            return File(dir(ctx), name)
        }

        fun size(ctx: Context, uri: Uri): Long = file(ctx, uri)?.length() ?: 0L

        fun clear(ctx: Context) { dir(ctx).listFiles()?.forEach { it.delete() } }
    }
}
