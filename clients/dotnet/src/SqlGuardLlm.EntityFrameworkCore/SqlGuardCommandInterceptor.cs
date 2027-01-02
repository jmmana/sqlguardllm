using System.Data.Common;
using System.Linq.Expressions;
using System.Runtime.CompilerServices;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Diagnostics;
using Microsoft.EntityFrameworkCore.Query;

namespace SqlGuardLlm.EntityFrameworkCore;

/// <summary>Settings of <see cref="SqlGuardCommandInterceptor"/>.</summary>
public sealed class SqlGuardInterceptorOptions
{
    /// <summary>
    /// Also check the SQL EF Core generates (LINQ queries, SaveChanges). Off by default: the guard is for SQL written by hand
    /// or by a model, and its read-only policy would reject EF's own INSERT/UPDATE. Raw SQL is always checked.
    /// </summary>
    public bool EnforceAll { get; set; }
    /// <summary>Where the context (user, tenant) comes from. It must not come from the model.</summary>
    public ISqlGuardContextProvider? Context { get; set; }
}

/// <summary>
/// EF Core interceptor that sends raw SQL commands (<c>FromSql</c>, <c>SqlQuery</c>, <c>ExecuteSql</c>), also when LINQ is composed
/// over them, through sqlguardllm and replaces the command text with the rewritten SQL before it reaches the database. A rejected command throws
/// <see cref="GuardViolationException"/>; a guard failure throws <see cref="SqlGuardException"/>: fail closed. The synchronous
/// paths block on the guard call. Command parameters are kept as they are.
/// </summary>
/// <remarks>
/// EF reports a composed query (<c>FromSqlRaw(sql).Where(...)</c>) as an ordinary LINQ command, so the interceptor also tags every
/// query when EF compiles it: with or without raw SQL. The tag travels with EF's cached SQL and is removed before execution. A LINQ
/// command with no tag (for example compiled by a context without this interceptor that shares EF's query cache) is checked.
/// </remarks>
public sealed class SqlGuardCommandInterceptor : DbCommandInterceptor, IQueryExpressionInterceptor
{
    // Random, so that no TagWith text can claim that a query has no raw SQL.
    private static readonly string LinqMark = "sqlguard:linq:" + Guid.NewGuid().ToString("N");
    private static readonly string RawMark = "sqlguard:raw:" + Guid.NewGuid().ToString("N");
    // Commands already recognised as plain LINQ, for a second SqlGuard interceptor on the same context.
    private static readonly ConditionalWeakTable<DbCommand, string> Plain = new();

    private readonly ISqlGuard _guard;
    private readonly SqlGuardInterceptorOptions _options;

    public SqlGuardCommandInterceptor(ISqlGuard guard, SqlGuardInterceptorOptions? options = null)
    {
        _guard = guard ?? throw new ArgumentNullException(nameof(guard));
        _options = options ?? new SqlGuardInterceptorOptions();
    }

    /// <summary>Tags the query as with or without raw SQL. EF calls it when it compiles a query, not on each execution.</summary>
    public Expression QueryCompilationStarting(Expression queryExpression, QueryExpressionEventData eventData)
    {
        var finder = new RawSqlFinder();
        finder.Visit(queryExpression);
        return new Tagger(finder.Found ? RawMark : LinqMark).Visit(queryExpression);
    }

    /// <summary>Removes the tags from the command and says whether it must go through the guard.</summary>
    private bool Applies(DbCommand command, CommandEventData e)
    {
        var raw = Remove(command, RawMark);
        var linq = Remove(command, LinqMark);
        if (_options.EnforceAll || e.CommandSource is CommandSource.FromSqlQuery or CommandSource.ExecuteSqlRaw) return true;
        if (e.CommandSource is not (CommandSource.LinqQuery or CommandSource.ExecuteDelete or CommandSource.ExecuteUpdate)) return false;
        if (raw) return true;
        if (linq)
        {
            Plain.AddOrUpdate(command, command.CommandText);
            return false;
        }
        return !(Plain.TryGetValue(command, out var text) && text == command.CommandText);
    }

    private static bool Remove(DbCommand command, string mark)
    {
        var line = "-- " + mark + Environment.NewLine;
        var text = command.CommandText;
        var at = text.IndexOf(line, StringComparison.Ordinal);
        if (at < 0) return false;
        text = text.Remove(at, line.Length);
        // EF puts one empty line after the tags; drop it when ours was the only one.
        if (at == 0 && text.StartsWith(Environment.NewLine, StringComparison.Ordinal)) text = text[Environment.NewLine.Length..];
        command.CommandText = text;
        return true;
    }

    private async ValueTask GuardAsync(DbCommand command, CommandEventData e, CancellationToken ct)
    {
        if (!Applies(command, e)) return;
        command.CommandText = await _guard.EnforceAsync(command.CommandText, _options.Context?.GetContext(), ct).ConfigureAwait(false);
    }

    private void Guard(DbCommand command, CommandEventData e)
        => GuardAsync(command, e, CancellationToken.None).AsTask().GetAwaiter().GetResult();

    public override InterceptionResult<DbDataReader> ReaderExecuting(DbCommand command, CommandEventData eventData, InterceptionResult<DbDataReader> result)
    { Guard(command, eventData); return result; }

    public override async ValueTask<InterceptionResult<DbDataReader>> ReaderExecutingAsync(DbCommand command, CommandEventData eventData, InterceptionResult<DbDataReader> result, CancellationToken cancellationToken = default)
    { await GuardAsync(command, eventData, cancellationToken).ConfigureAwait(false); return result; }

    public override InterceptionResult<int> NonQueryExecuting(DbCommand command, CommandEventData eventData, InterceptionResult<int> result)
    { Guard(command, eventData); return result; }

    public override async ValueTask<InterceptionResult<int>> NonQueryExecutingAsync(DbCommand command, CommandEventData eventData, InterceptionResult<int> result, CancellationToken cancellationToken = default)
    { await GuardAsync(command, eventData, cancellationToken).ConfigureAwait(false); return result; }

    public override InterceptionResult<object> ScalarExecuting(DbCommand command, CommandEventData eventData, InterceptionResult<object> result)
    { Guard(command, eventData); return result; }

    public override async ValueTask<InterceptionResult<object>> ScalarExecutingAsync(DbCommand command, CommandEventData eventData, InterceptionResult<object> result, CancellationToken cancellationToken = default)
    { await GuardAsync(command, eventData, cancellationToken).ConfigureAwait(false); return result; }

    private sealed class RawSqlFinder : ExpressionVisitor
    {
        public bool Found { get; private set; }

        protected override Expression VisitExtension(Expression node)
        {
            // EF marks these types as internal. If a version removes them, every query compilation fails: nothing runs unchecked.
#pragma warning disable EF1001
            Found |= node is Microsoft.EntityFrameworkCore.Query.Internal.FromSqlQueryRootExpression
                or Microsoft.EntityFrameworkCore.Query.Internal.SqlQueryRootExpression;
#pragma warning restore EF1001
            return base.VisitExtension(node);
        }
    }

    /// <summary>Puts <c>TagWith(mark)</c> on the first query root; EF collects tags from anywhere in the tree.</summary>
    private sealed class Tagger : ExpressionVisitor
    {
        private static readonly System.Reflection.MethodInfo TagWith =
            typeof(EntityFrameworkQueryableExtensions).GetMethod(nameof(EntityFrameworkQueryableExtensions.TagWith))!;
        private readonly string _mark;
        private bool _done;

        public Tagger(string mark) => _mark = mark;

        protected override Expression VisitExtension(Expression node)
        {
            if (_done || node is not QueryRootExpression root) return base.VisitExtension(node);
            _done = true;
            return Expression.Call(TagWith.MakeGenericMethod(root.ElementType), root, Expression.Constant(_mark));
        }
    }
}

public static class SqlGuardDbContextOptionsExtensions
{
    /// <summary>Adds <see cref="SqlGuardCommandInterceptor"/> to the context options.</summary>
    public static DbContextOptionsBuilder UseSqlGuard(this DbContextOptionsBuilder builder, ISqlGuard guard, SqlGuardInterceptorOptions? options = null)
    {
        ArgumentNullException.ThrowIfNull(builder);
        return builder.AddInterceptors(new SqlGuardCommandInterceptor(guard, options));
    }

    /// <inheritdoc cref="UseSqlGuard(DbContextOptionsBuilder, ISqlGuard, SqlGuardInterceptorOptions?)"/>
    public static DbContextOptionsBuilder<TContext> UseSqlGuard<TContext>(this DbContextOptionsBuilder<TContext> builder, ISqlGuard guard, SqlGuardInterceptorOptions? options = null)
        where TContext : DbContext
        => (DbContextOptionsBuilder<TContext>)UseSqlGuard((DbContextOptionsBuilder)builder, guard, options);
}
