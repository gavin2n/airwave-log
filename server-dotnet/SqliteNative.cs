using System.Runtime.InteropServices;
using System.Text;

namespace AirwaveLog.Server;

/// <summary>
/// Minimal Native-AOT-safe wrapper over system libsqlite3 using source-generated LibraryImport.
/// Avoids reflection and external NuGet dependencies completely.
/// </summary>
internal static partial class LibSqlite3
{
    private const string Lib = "sqlite3";
    public const int SQLITE_OK = 0;
    public const int SQLITE_ROW = 100;
    public const int SQLITE_DONE = 101;
    public const int SQLITE_NULL = 5;
    public const int SQLITE_OPEN_READWRITE = 0x00000002;
    public const int SQLITE_OPEN_CREATE = 0x00000004;
    public const int SQLITE_OPEN_FULLMUTEX = 0x00010000;
    public static readonly nint SQLITE_TRANSIENT = -1;

    [LibraryImport(Lib, StringMarshalling = StringMarshalling.Utf8)]
    public static partial int sqlite3_open_v2(string filename, out nint db, int flags, nint vfs);

    [LibraryImport(Lib)]
    public static partial int sqlite3_close_v2(nint db);

    [LibraryImport(Lib, StringMarshalling = StringMarshalling.Utf8)]
    public static partial int sqlite3_exec(nint db, string sql, nint callback, nint arg, out nint errmsg);

    [LibraryImport(Lib)]
    public static partial void sqlite3_free(nint ptr);

    [LibraryImport(Lib)]
    public static partial nint sqlite3_errmsg(nint db);

    [LibraryImport(Lib, StringMarshalling = StringMarshalling.Utf8)]
    public static partial int sqlite3_prepare_v2(nint db, string sql, int nByte, out nint stmt, nint tail);

    [LibraryImport(Lib)]
    public static partial int sqlite3_finalize(nint stmt);

    [LibraryImport(Lib)]
    public static partial int sqlite3_step(nint stmt);

    [LibraryImport(Lib)]
    public static partial int sqlite3_changes(nint db);

    [LibraryImport(Lib)]
    public static partial long sqlite3_last_insert_rowid(nint db);

    [LibraryImport(Lib)]
    public static partial int sqlite3_bind_null(nint stmt, int idx);

    [LibraryImport(Lib)]
    public static partial int sqlite3_bind_int64(nint stmt, int idx, long val);

    [LibraryImport(Lib)]
    public static partial int sqlite3_bind_double(nint stmt, int idx, double val);

    [LibraryImport(Lib, StringMarshalling = StringMarshalling.Utf8)]
    public static partial int sqlite3_bind_text(nint stmt, int idx, string val, int nByte, nint destructor);

    [LibraryImport(Lib)]
    public static partial int sqlite3_column_type(nint stmt, int col);

    [LibraryImport(Lib)]
    public static partial long sqlite3_column_int64(nint stmt, int col);

    [LibraryImport(Lib)]
    public static partial double sqlite3_column_double(nint stmt, int col);

    [LibraryImport(Lib)]
    public static partial nint sqlite3_column_text(nint stmt, int col);

    [LibraryImport(Lib)]
    public static partial int sqlite3_column_bytes(nint stmt, int col);

    [LibraryImport(Lib)]
    public static partial int sqlite3_get_autocommit(nint db);

    public static string PtrToUtf8(nint ptr) => ptr == 0 ? "" : (Marshal.PtrToStringUTF8(ptr) ?? "");
    public static string PtrToUtf8(nint ptr, int byteLen) =>
        (ptr == 0 || byteLen <= 0) ? "" : (Marshal.PtrToStringUTF8(ptr, byteLen) ?? "");
}

internal sealed class SqliteDb : IDisposable
{
    private nint _handle;
    private bool _disposed;
    private readonly object _gate = new();

    private void ThrowIfDisposed()
    {
        if (_disposed || _handle == 0)
            throw new ObjectDisposedException(nameof(SqliteDb));
    }

    public SqliteDb(string path)
    {
        var dir = Path.GetDirectoryName(path);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        var flags = LibSqlite3.SQLITE_OPEN_READWRITE | LibSqlite3.SQLITE_OPEN_CREATE | LibSqlite3.SQLITE_OPEN_FULLMUTEX;
        var rc = LibSqlite3.sqlite3_open_v2(path, out var h, flags, 0);
        if (rc != LibSqlite3.SQLITE_OK)
        {
            var err = LibSqlite3.PtrToUtf8(LibSqlite3.sqlite3_errmsg(h));
            if (h != 0) LibSqlite3.sqlite3_close_v2(h);
            throw new InvalidOperationException($"sqlite3_open_v2 failed ({rc}): {err}");
        }
        _handle = h;
        Exec("PRAGMA busy_timeout=5000; PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;");
    }

    public T WithLock<T>(Func<SqliteDb, T> action)
    {
        lock (_gate)
        {
            ThrowIfDisposed();
            return action(this);
        }
    }

    public void WithLock(Action<SqliteDb> action)
    {
        lock (_gate)
        {
            ThrowIfDisposed();
            action(this);
        }
    }

    public void Exec(string sql)
    {
        ThrowIfDisposed();
        nint errPtr = 0;
        try
        {
            var rc = LibSqlite3.sqlite3_exec(_handle, sql, 0, 0, out errPtr);
            if (rc != LibSqlite3.SQLITE_OK)
            {
                var err = LibSqlite3.PtrToUtf8(errPtr);
                throw new InvalidOperationException($"sqlite3_exec failed ({rc}): {err}");
            }
        }
        finally
        {
            if (errPtr != 0) LibSqlite3.sqlite3_free(errPtr);
        }
    }

    public SqliteStmt Prepare(string sql)
    {
        ThrowIfDisposed();
        var rc = LibSqlite3.sqlite3_prepare_v2(_handle, sql, -1, out var stmt, 0);
        if (rc != LibSqlite3.SQLITE_OK)
            throw new InvalidOperationException($"sqlite3_prepare_v2 failed ({rc}): {LastError()} | SQL: {sql}");
        return new SqliteStmt(this, stmt);
    }

    public int Changes()
    {
        ThrowIfDisposed();
        return LibSqlite3.sqlite3_changes(_handle);
    }

    public long LastInsertRowId()
    {
        ThrowIfDisposed();
        return LibSqlite3.sqlite3_last_insert_rowid(_handle);
    }

    public bool IsAutoCommit()
    {
        ThrowIfDisposed();
        return LibSqlite3.sqlite3_get_autocommit(_handle) != 0;
    }

    public string LastError()
    {
        ThrowIfDisposed();
        return LibSqlite3.PtrToUtf8(LibSqlite3.sqlite3_errmsg(_handle));
    }

    public void Dispose()
    {
        lock (_gate)
        {
            if (_disposed) return;
            _disposed = true;
            if (_handle != 0)
            {
                LibSqlite3.sqlite3_close_v2(_handle);
                _handle = 0;
            }
        }
    }
}

internal sealed class SqliteStmt : IDisposable
{
    private readonly SqliteDb _db;
    private nint _stmt;

    public SqliteStmt(SqliteDb db, nint stmt)
    {
        _db = db;
        _stmt = stmt;
    }

    private void ThrowIfDisposed()
    {
        if (_stmt == 0) throw new ObjectDisposedException(nameof(SqliteStmt));
    }

    public SqliteStmt BindNull(int idx) { ThrowIfDisposed(); Check(LibSqlite3.sqlite3_bind_null(_stmt, idx)); return this; }
    public SqliteStmt BindInt(int idx, long val) { ThrowIfDisposed(); Check(LibSqlite3.sqlite3_bind_int64(_stmt, idx, val)); return this; }
    public SqliteStmt BindIntNullable(int idx, long? val) => val.HasValue ? BindInt(idx, val.Value) : BindNull(idx);
    public SqliteStmt BindDouble(int idx, double val) { ThrowIfDisposed(); Check(LibSqlite3.sqlite3_bind_double(_stmt, idx, val)); return this; }
    public SqliteStmt BindDoubleNullable(int idx, double? val) => val.HasValue ? BindDouble(idx, val.Value) : BindNull(idx);

    public SqliteStmt BindText(int idx, string? val)
    {
        ThrowIfDisposed();
        if (val is null) return BindNull(idx);
        var byteLen = Encoding.UTF8.GetByteCount(val);
        Check(LibSqlite3.sqlite3_bind_text(_stmt, idx, val, byteLen, LibSqlite3.SQLITE_TRANSIENT));
        return this;
    }

    public bool StepRow()
    {
        ThrowIfDisposed();
        var rc = LibSqlite3.sqlite3_step(_stmt);
        if (rc == LibSqlite3.SQLITE_ROW) return true;
        if (rc == LibSqlite3.SQLITE_DONE) return false;
        throw new InvalidOperationException($"sqlite3_step failed ({rc}): {_db.LastError()}");
    }

    public void StepDone()
    {
        while (StepRow()) { }
    }

    public bool IsNull(int col) { ThrowIfDisposed(); return LibSqlite3.sqlite3_column_type(_stmt, col) == LibSqlite3.SQLITE_NULL; }
    public long GetInt(int col) => IsNull(col) ? 0L : LibSqlite3.sqlite3_column_int64(_stmt, col);
    public long? GetIntNullable(int col) => IsNull(col) ? null : LibSqlite3.sqlite3_column_int64(_stmt, col);
    public double? GetDoubleNullable(int col) => IsNull(col) ? null : LibSqlite3.sqlite3_column_double(_stmt, col);
    public string GetText(int col)
    {
        if (IsNull(col)) return "";
        var ptr = LibSqlite3.sqlite3_column_text(_stmt, col);
        var len = LibSqlite3.sqlite3_column_bytes(_stmt, col);
        return LibSqlite3.PtrToUtf8(ptr, len);
    }
    public string? GetTextNullable(int col)
    {
        if (IsNull(col)) return null;
        var ptr = LibSqlite3.sqlite3_column_text(_stmt, col);
        var len = LibSqlite3.sqlite3_column_bytes(_stmt, col);
        return LibSqlite3.PtrToUtf8(ptr, len);
    }

    private void Check(int rc)
    {
        if (rc != LibSqlite3.SQLITE_OK)
            throw new InvalidOperationException($"sqlite3 bind failed ({rc}): {_db.LastError()}");
    }

    public void Dispose()
    {
        if (_stmt != 0)
        {
            LibSqlite3.sqlite3_finalize(_stmt);
            _stmt = 0;
        }
    }
}
