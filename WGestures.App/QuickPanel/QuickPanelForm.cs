using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace WGestures.App.QuickPanel
{
    internal sealed class CompactTile : Button
    {
        internal bool Empty, Selected, CutPending;
        internal float LayoutScale = 1;
        internal float UserScale = 1;
        internal Color MutedColor, HoverColor, LineColor, AccentColor, HoverLineColor,
            TileColor, TileLineColor, EmptyColor, HoverTextColor;
        internal int CornerRadius = 14;
        internal bool Underline, EmptyDashed, BuiltIn;
        private bool _hover;
        internal CompactTile() { DoubleBuffered = true; }
        protected override void OnMouseEnter(EventArgs e) { _hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hover = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
        protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.Clear(BackColor);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            var highlighted = _hover || (Focused && ShowFocusCues);
            using (var path = QuickPanelForm.RoundedPath(new RectangleF(UserScale, UserScale,
                Width - 2 * UserScale, Height - 2 * UserScale), CornerRadius * LayoutScale))
            {
                using (var brush = new SolidBrush(highlighted ? HoverColor : Empty ? EmptyColor : TileColor))
                    g.FillPath(brush, path);
                using (var pen = new Pen(highlighted ? HoverLineColor : Empty && BuiltIn ? LineColor : TileLineColor, UserScale)
                    { DashStyle = Empty && EmptyDashed && !highlighted ? DashStyle.Dash : DashStyle.Solid })
                    g.DrawPath(pen, path);
                if (highlighted && Underline)
                    using (var pen = new Pen(AccentColor, 2 * LayoutScale))
                        g.DrawLine(pen, CornerRadius * LayoutScale, Height - 3 * LayoutScale,
                            Width - CornerRadius * LayoutScale, Height - 3 * LayoutScale);
                if (Selected || (Focused && ShowFocusCues))
                    using (var pen = new Pen(AccentColor, UserScale)) g.DrawPath(pen, path);
            }
            var size = 36 * LayoutScale;
            var rect = new RectangleF((Width - size) / 2, 10 * LayoutScale, size, size);
            if (Empty)
            {
                if (!BuiltIn)
                    using (var path = QuickPanelForm.RoundedPath(rect, 11 * LayoutScale))
                    using (var pen = new Pen(LineColor, UserScale) { DashStyle = DashStyle.Dash }) g.DrawPath(pen, path);
                using (var pen = new Pen(highlighted ? HoverTextColor : MutedColor, Math.Max(UserScale, LayoutScale)))
                {
                    var cx = rect.Left + size / 2; var cy = rect.Top + size / 2; var arm = 5 * LayoutScale;
                    g.DrawLine(pen, cx - arm, cy, cx + arm, cy); g.DrawLine(pen, cx, cy - arm, cx, cy + arm);
                }
            }
            else if (Image != null) { g.InterpolationMode = InterpolationMode.HighQualityBicubic; g.DrawImage(Image, rect); }
            using (var format = new StringFormat { Alignment = StringAlignment.Center,
                LineAlignment = StringAlignment.Center, Trimming = StringTrimming.EllipsisCharacter,
                FormatFlags = StringFormatFlags.LineLimit })
            using (var brush = new SolidBrush(highlighted ? HoverTextColor : Empty ? MutedColor : ForeColor))
                g.DrawString(Text, Font, brush, LabelBounds, format);
            if (CutPending)
                using (var veil = new SolidBrush(Color.FromArgb(130, BackColor))) g.FillRectangle(veil, ClientRectangle);
        }

        internal RectangleF LabelBounds { get { return new RectangleF(3 * LayoutScale,
            50 * LayoutScale, Width - 6 * LayoutScale, 30 * LayoutScale); } }
    }

    internal sealed class PanelNavigationButton : Button
    {
        internal string Glyph;
        internal bool CurrentPage;
        internal float LayoutScale = 1;
        internal Color SurfaceColor, HoverColor, LineColor, AccentColor;
        private bool _hover;

        internal PanelNavigationButton() { DoubleBuffered = true; FlatStyle = FlatStyle.Flat; }
        protected override void OnMouseEnter(EventArgs e) { _hover = true; Invalidate(); base.OnMouseEnter(e); }
        protected override void OnMouseLeave(EventArgs e) { _hover = false; Invalidate(); base.OnMouseLeave(e); }
        protected override void OnGotFocus(EventArgs e) { Invalidate(); base.OnGotFocus(e); }
        protected override void OnLostFocus(EventArgs e) { Invalidate(); base.OnLostFocus(e); }
        protected override void OnPaint(PaintEventArgs e)
        {
            var g = e.Graphics;
            g.Clear(BackColor);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            var color = CurrentPage ? BackColor : ForeColor;
            if (!Enabled) color = Color.FromArgb((color.R + BackColor.R * 2) / 3,
                (color.G + BackColor.G * 2) / 3, (color.B + BackColor.B * 2) / 3);
            using (var path = QuickPanelForm.RoundedPath(new RectangleF(LayoutScale, LayoutScale,
                Width - 2 * LayoutScale, Height - 2 * LayoutScale), 9 * LayoutScale))
            {
                using (var brush = new SolidBrush(CurrentPage ? ForeColor : _hover && Enabled ? HoverColor : SurfaceColor))
                    g.FillPath(brush, path);
                using (var pen = new Pen(Focused && ShowFocusCues ? AccentColor : CurrentPage ? ForeColor : LineColor,
                    (Focused && ShowFocusCues ? 2 : 1) * LayoutScale)) g.DrawPath(pen, path);
            }
            if (Glyph == null)
            {
                TextRenderer.DrawText(g, Text, Font, ClientRectangle, color,
                    TextFormatFlags.HorizontalCenter | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding);
                return;
            }
            var cx = Width / 2F; var cy = Height / 2F; var s = LayoutScale;
            using (var pen = new Pen(color, 2.4F * s) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
            {
                if (Glyph == "previous" || Glyph == "next")
                {
                    var direction = Glyph == "next" ? 1 : -1;
                    // Match the open 60-degree chevrons in the GNOME panel.
                    var halfWidth = 7F * (float)Math.Sqrt(3) / 2;
                    pen.Width = 1.8F * s;
                    g.DrawLines(pen, new[] { new PointF(cx - direction * halfWidth * s, cy - 7 * s),
                        new PointF(cx + direction * halfWidth * s, cy),
                        new PointF(cx - direction * halfWidth * s, cy + 7 * s) });
                }
                else if (Glyph == "add")
                {
                    g.DrawLine(pen, cx - 8 * s, cy, cx + 8 * s, cy);
                    g.DrawLine(pen, cx, cy - 8 * s, cx, cy + 8 * s);
                }
                else if (Glyph == "delete")
                {
                    pen.Width = 1.8F * s;
                    g.DrawLine(pen, cx - 7 * s, cy - 5 * s, cx + 7 * s, cy - 5 * s);
                    g.DrawLines(pen, new[] { new PointF(cx - 5 * s, cy - 2 * s), new PointF(cx - 4 * s, cy + 7 * s),
                        new PointF(cx + 4 * s, cy + 7 * s), new PointF(cx + 5 * s, cy - 2 * s) });
                    g.DrawLines(pen, new[] { new PointF(cx - 3 * s, cy - 5 * s), new PointF(cx - 3 * s, cy - 8 * s),
                        new PointF(cx + 3 * s, cy - 8 * s), new PointF(cx + 3 * s, cy - 5 * s) });
                    g.DrawLine(pen, cx - 1.5F * s, cy - 1 * s, cx - 1.5F * s, cy + 4 * s);
                    g.DrawLine(pen, cx + 1.5F * s, cy - 1 * s, cx + 1.5F * s, cy + 4 * s);
                }
            }
        }
    }

    // Keep ToolStrip's native focus, dismissal and keyboard handling. Only its
    // appearance and preferred geometry belong to the quick panel.
    internal sealed class PanelItemMenu : ContextMenuStrip
    {
        internal static readonly Color Surface = Color.FromArgb(48, 55, 65);
        internal static readonly Color TextColor = Color.FromArgb(242, 245, 250);
        internal static readonly Color Hover = Color.FromArgb(68, 79, 94);
        internal static readonly Color Edge = Color.FromArgb(69, 79, 93);
        internal static readonly Color Danger = Color.FromArgb(255, 192, 186);
        internal readonly float LayoutScale;
        private readonly Font _menuFont;

        internal PanelItemMenu(float scale)
        {
            LayoutScale = scale;
            AutoSize = true;
            ShowImageMargin = false;
            ShowCheckMargin = false;
            ShowItemToolTips = false;
            BackColor = Surface;
            ForeColor = TextColor;
            Padding = new Padding(Px(6));
            _menuFont = new Font("Segoe UI", 13 * scale, FontStyle.Regular, GraphicsUnit.Pixel);
            Font = _menuFont;
            Renderer = new GraphiteRenderer(this);
        }

        internal int Px(float value) { return Math.Max(1, (int)Math.Round(value * LayoutScale)); }
        // ToolStripDropDownMenu recalculates Padding from this property during
        // every layout; assigning Padding only in the constructor is not enough.
        protected override Padding DefaultPadding
        {
            get { return LayoutScale > 0 ? new Padding(Px(6)) : base.DefaultPadding; }
        }
        internal ToolStripMenuItem Action(string text, string glyph)
        {
            return new GraphiteItem(this, text, glyph);
        }
        internal void Separate() { Items.Add(new GraphiteSeparator(this)); }
        public override Size GetPreferredSize(Size proposedSize)
        {
            if (LayoutScale <= 0) return base.GetPreferredSize(proposedSize);
            var height = Padding.Vertical;
            foreach (ToolStripItem item in Items) height += item.GetPreferredSize(proposedSize).Height;
            return new Size(Px(198), height);
        }
        protected override void OnSizeChanged(EventArgs e)
        {
            base.OnSizeChanged(e);
            if (Width < 2 || Height < 2 || LayoutScale <= 0) return;
            using (var path = QuickPanelForm.RoundedPath(new RectangleF(0, 0, Width, Height), 12 * LayoutScale))
            {
                var old = Region;
                Region = new Region(path);
                if (old != null) old.Dispose();
            }
        }
        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);
            if (disposing && _menuFont != null) _menuFont.Dispose();
        }

        private sealed class GraphiteItem : ToolStripMenuItem
        {
            private readonly PanelItemMenu _menu;
            internal readonly string Glyph;
            internal GraphiteItem(PanelItemMenu menu, string text, string glyph) : base(text)
            {
                _menu = menu; Glyph = glyph;
                Margin = Padding.Empty;
                Padding = Padding.Empty;
                ShowShortcutKeys = false;
                AccessibleName = text;
            }
            public override Size GetPreferredSize(Size constrainingSize)
            {
                if (_menu == null) return base.GetPreferredSize(constrainingSize);
                return new Size(_menu.Px(186), _menu.Px(32));
            }
        }

        private sealed class GraphiteSeparator : ToolStripSeparator
        {
            private readonly PanelItemMenu _menu;
            internal GraphiteSeparator(PanelItemMenu menu) { _menu = menu; Margin = Padding.Empty; }
            public override Size GetPreferredSize(Size constrainingSize)
            {
                if (_menu == null) return base.GetPreferredSize(constrainingSize);
                return new Size(_menu.Px(186), _menu.Px(11));
            }
        }

        private sealed class GraphiteRenderer : ToolStripRenderer
        {
            private readonly PanelItemMenu _menu;
            internal GraphiteRenderer(PanelItemMenu menu) { _menu = menu; }
            protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e)
            {
                e.Graphics.Clear(Surface);
            }
            protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
            {
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                var inset = .5F * _menu.LayoutScale;
                using (var path = QuickPanelForm.RoundedPath(new RectangleF(inset, inset,
                    e.ToolStrip.Width - 2 * inset, e.ToolStrip.Height - 2 * inset), 12 * _menu.LayoutScale))
                using (var pen = new Pen(Edge, _menu.LayoutScale)) e.Graphics.DrawPath(pen, path);
            }
            protected override void OnRenderImageMargin(ToolStripRenderEventArgs e) { }
            protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
            {
                if (!e.Item.Selected || !e.Item.Enabled) return;
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using (var path = QuickPanelForm.RoundedPath(new RectangleF(0, 0,
                    e.Item.Width, e.Item.Height), 7 * _menu.LayoutScale))
                using (var brush = new SolidBrush(Hover)) e.Graphics.FillPath(brush, path);
            }
            protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
            {
                using (var pen = new Pen(Edge, _menu.LayoutScale))
                    e.Graphics.DrawLine(pen, _menu.Px(8), e.Item.Height / 2F,
                        e.Item.Width - _menu.Px(8), e.Item.Height / 2F);
            }
            protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
            {
                var item = e.Item as GraphiteItem;
                var color = !e.Item.Enabled ? Color.FromArgb(179, 191, 206)
                    : item != null && item.Glyph == "delete" ? Danger : TextColor;
                var left = _menu.Px(37);
                var textBounds = new Rectangle(left, 0, Math.Max(1, e.Item.Width - left - _menu.Px(9)), e.Item.Height);
                TextRenderer.DrawText(e.Graphics, e.Text, e.TextFont, textBounds, color,
                    TextFormatFlags.Left | TextFormatFlags.VerticalCenter | TextFormatFlags.NoPadding |
                    TextFormatFlags.NoPrefix | TextFormatFlags.SingleLine);
                if (item == null) return;
                var state = e.Graphics.Save();
                e.Graphics.TranslateTransform(9 * _menu.LayoutScale, (e.Item.Height - 18 * _menu.LayoutScale) / 2);
                e.Graphics.ScaleTransform(.75F * _menu.LayoutScale, .75F * _menu.LayoutScale);
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
                using (var pen = new Pen(color, 1.8F) { StartCap = LineCap.Round, EndCap = LineCap.Round, LineJoin = LineJoin.Round })
                    DrawGlyph(e.Graphics, pen, item.Glyph);
                e.Graphics.Restore(state);
            }

            private static void DrawGlyph(Graphics g, Pen pen, string glyph)
            {
                switch (glyph)
                {
                    case PanelItemTypes.Application:
                        g.DrawRectangle(pen, 3, 4, 18, 16); g.DrawLine(pen, 3, 9, 21, 9);
                        g.DrawLine(pen, 6, 6.5F, 6.5F, 6.5F); g.DrawLine(pen, 9, 6.5F, 9.5F, 6.5F); break;
                    case PanelItemTypes.File:
                        g.DrawLines(pen, new[] { new PointF(14, 3), new PointF(5, 3), new PointF(5, 21),
                            new PointF(19, 21), new PointF(19, 8), new PointF(14, 3), new PointF(14, 8), new PointF(19, 8) }); break;
                    case PanelItemTypes.Folder:
                        g.DrawPolygon(pen, new[] { new PointF(3, 5), new PointF(9, 5), new PointF(11, 8),
                            new PointF(21, 8), new PointF(21, 20), new PointF(3, 20) }); break;
                    case PanelItemTypes.Url:
                        g.DrawEllipse(pen, 3, 3, 18, 18); g.DrawEllipse(pen, 8, 3, 8, 18); g.DrawLine(pen, 3, 12, 21, 12); break;
                    case PanelItemTypes.Command:
                        g.DrawRectangle(pen, 2, 4, 20, 16);
                        g.DrawLines(pen, new[] { new PointF(6, 9), new PointF(9, 12), new PointF(6, 15) });
                        g.DrawLine(pen, 12, 15, 18, 15); break;
                    case "edit":
                        g.DrawPolygon(pen, new[] { new PointF(4, 20), new PointF(5, 15), new PointF(16, 4),
                            new PointF(20, 8), new PointF(9, 19) }); g.DrawLine(pen, 14, 6, 18, 10); break;
                    case "copy":
                        g.DrawRectangle(pen, 8, 8, 12, 13); g.DrawLines(pen, new[] { new PointF(15, 5),
                            new PointF(15, 3), new PointF(3, 3), new PointF(3, 16), new PointF(5, 16) }); break;
                    case "cut":
                        g.DrawEllipse(pen, 3, 3, 6, 6); g.DrawEllipse(pen, 3, 15, 6, 6);
                        g.DrawLine(pen, 8, 8, 21, 21); g.DrawLine(pen, 8, 16, 21, 3); break;
                    case "paste":
                        g.DrawLines(pen, new[] { new PointF(8, 5), new PointF(4, 5), new PointF(4, 21),
                            new PointF(20, 21), new PointF(20, 5), new PointF(16, 5) });
                        g.DrawRectangle(pen, 8, 3, 8, 4); break;
                    case "delete":
                        g.DrawLine(pen, 3, 6, 21, 6); g.DrawRectangle(pen, 9, 3, 6, 3);
                        g.DrawLines(pen, new[] { new PointF(5, 9), new PointF(6, 21), new PointF(18, 21), new PointF(19, 9) });
                        g.DrawLine(pen, 10, 10, 10, 17); g.DrawLine(pen, 14, 10, 14, 17); break;
                }
            }
        }
    }

    internal sealed class QuickPanelForm : Form
    {
        private readonly PanelStore _store = new PanelStore();
        private readonly TableLayoutPanel _grid = new TableLayoutPanel();
        private readonly ToolTip _tooltip = new ToolTip();
        private readonly Button[] _tiles = new Button[PanelConfig.SlotCount];
        // 图标与空格子加号按 (类型|目标|尺寸) 缓存，避免每次弹出面板重复
        // 提取 shell 图标导致显示迟滞。缓存条目数量有限，常驻不释放。
        private static readonly Dictionary<string, Image> IconCache =
            new Dictionary<string, Image>(StringComparer.OrdinalIgnoreCase);
        private readonly HashSet<string> _iconLoads =
            new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private readonly HashSet<string> _faviconFetches =
            new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private PanelConfig _config;
        private DateTime _configStamp;
        private bool _editing;
        private const string InternalDragFormat = "CrossGestures.PanelItem.Move.v1";
        private readonly string _instanceToken = Guid.NewGuid().ToString("N");
        private string _activeDragToken;
        private PanelSlotSnapshot _dragSource;
        private Rectangle _dragThreshold;
        private bool _dragging, _suppressMouseUp;
        private int _selectedIndex;
        private sealed class ClipboardEntry
        {
            internal PanelSlotSnapshot Source;
            internal bool Cut;
        }
        private ClipboardEntry _clipboard;
        private bool _menuActionPending;
        private bool _tilesDirty = true;
        private bool _panelVisible;
        private bool _nativeWindowShownOnce;
        private bool _priming;
        private int _shownTicks = Environment.TickCount - 100_000;
        private float _scale = 1F;
        private float _baseScale = 1F;
        private int _appliedScalePercent = 100;
        private uint _appliedDpi;
        private Size _appliedWorkingAreaSize;
        private bool _expanded;
        private int _visibleRows = 1;
        private readonly Label _heading = new Label { Text = "快捷启动", TextAlign = ContentAlignment.MiddleLeft };
        private readonly Button _expand = new Button { Text = "展开", FlatStyle = FlatStyle.Flat, TabStop = true };
        private readonly PanelNavigationButton _previousPage = new PanelNavigationButton { Glyph = "previous" };
        private readonly PanelNavigationButton _nextPage = new PanelNavigationButton { Glyph = "next" };
        private readonly PanelNavigationButton _addPage = new PanelNavigationButton { Glyph = "add" };
        private readonly PanelNavigationButton _deletePage = new PanelNavigationButton { Glyph = "delete" };
        private readonly List<Control> _pageNumbers = new List<Control>();
        private readonly Label _count = new Label { TextAlign = ContentAlignment.MiddleLeft };
        private readonly Label _escape = new Label { Text = "Esc 关闭", TextAlign = ContentAlignment.MiddleRight };
        private Color _muted;
        private Color _line;
        private Font _panelFont;
        private Font _tileFont;
        private readonly Func<string> _getSkin;
        private readonly Func<int> _getScalePercent;
        private readonly Func<bool> _getDefaultExpanded;
        private int _cornerRadius = 24;
        private Color _headerColor;

        private const int LogicalWidth = 380;
        private const int LogicalHeight = 226;

        public event Action<bool> PanelVisibilityChanged;
        public Action<string> NotifyError { get; set; }
        internal ContextMenuStrip ActiveItemMenu { get; private set; }
        private readonly Timer _focusWatch = new Timer();

        // Publish one immutable snapshot: low-level hooks must never read a
        // Control's bounds/visibility from their input thread.
        private sealed class InputState
        {
            internal readonly Rectangle Bounds, MenuBounds;
            internal readonly bool Visible, Editing, MenuActive, CanDismiss;
            internal InputState(Rectangle bounds, Rectangle menuBounds, bool visible,
                bool editing, bool menuActive, bool canDismiss)
            { Bounds = bounds; MenuBounds = menuBounds; Visible = visible;
              Editing = editing; MenuActive = menuActive; CanDismiss = canDismiss; }
        }
        private volatile InputState _inputState = new InputState(
            Rectangle.Empty, Rectangle.Empty, false, false, false, false);

        internal bool CanDismiss { get { return _inputState.CanDismiss; } }
        internal bool CanToggleFromKeyboard
        {
            get { var state = _inputState; return !state.Editing && !state.MenuActive; }
        }
        internal bool ContainsPopupPoint(Point point)
        {
            var state = _inputState;
            return state.Visible && (state.Bounds.Contains(point) || state.MenuBounds.Contains(point));
        }
        internal bool ContainsGestureSurface(Point point)
        {
            var state = _inputState;
            return state.MenuActive || (state.Visible && !state.Editing && state.Bounds.Contains(point));
        }
        private void PublishInputState()
        {
            var menuActive = ActiveItemMenu != null && !ActiveItemMenu.IsDisposed;
            var menuBounds = menuActive && ActiveItemMenu.Visible ? ActiveItemMenu.Bounds : Rectangle.Empty;
            _inputState = new InputState(Bounds, menuBounds, _panelVisible,
                _editing || _menuActionPending || _dragging, menuActive,
                _panelVisible && !_dragging && !_menuActionPending && (!_editing || menuActive));
        }

        /// <summary>面板右键菜单是否处于打开状态（可从钩子线程读取）。</summary>
        internal bool MenuActive { get { return _inputState.MenuActive; } }

        /// <summary>
        /// 编辑对话框/右键菜单打开期间为真（可从钩子线程读取）。此状态下
        /// 面板表面的右键/X 键不再让给格子，手势在对话框输入框中照常可用。
        /// </summary>
        internal bool Editing { get { return _inputState.Editing; } }

        public QuickPanelForm(Func<string> getSkin = null) : this(getSkin, null) { }

        public QuickPanelForm(Func<string> getSkin, Func<int> getScalePercent)
            : this(getSkin, getScalePercent, null) { }

        public QuickPanelForm(Func<string> getSkin, Func<int> getScalePercent, Func<bool> getDefaultExpanded)
        {
            _getSkin = getSkin ?? (() => "system");
            _getScalePercent = getScalePercent ?? (() => 100);
            _getDefaultExpanded = getDefaultExpanded ?? (() => false);
            AutoScaleMode = AutoScaleMode.None;
            FormBorderStyle = FormBorderStyle.None;
            StartPosition = FormStartPosition.Manual;
            ShowInTaskbar = false;
            TopMost = true;
            KeyPreview = true;
            DoubleBuffered = true;
            ClientSize = new Size(LogicalWidth, LogicalHeight);
            Padding = Padding.Empty;
            Text = "CrossGestures 快捷启动";
            LocationChanged += delegate { PublishInputState(); };
            SizeChanged += delegate { PublishInputState(); };

            _grid.Margin = Padding.Empty;
            _grid.ColumnCount = 4;
            _grid.RowCount = 4;
            for (var index = 0; index < 4; index++)
            {
                _grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 25));
                _grid.RowStyles.Add(new RowStyle(SizeType.Absolute, 0));
            }
            for (var index = 0; index < PanelConfig.SlotCount; index++)
            {
                _tiles[index] = CreateTile(index);
                _grid.Controls.Add(_tiles[index], index % 4, index / 4);
            }
            Controls.Add(_grid);
            Controls.AddRange(new Control[] { _heading, _expand, _count, _escape,
                _previousPage, _nextPage, _addPage, _deletePage });
            foreach (Control control in Controls)
                control.MouseWheel += delegate(object sender, MouseEventArgs e) { OnMouseWheel(e); };
            var pageButtons = new[] { _previousPage, _nextPage, _addPage, _deletePage };
            var pageLabels = new[] { "上一页", "下一页", "新增页面", "删除当前页" };
            for (var i = 0; i < pageButtons.Length; i++)
            {
                pageButtons[i].FlatAppearance.BorderSize = 0;
                pageButtons[i].AccessibleName = pageLabels[i];
                _tooltip.SetToolTip(pageButtons[i], pageLabels[i]);
            }
            _previousPage.Click += delegate { ChangePage(-1); };
            _nextPage.Click += delegate { ChangePage(1); };
            _addPage.Click += delegate { AddPage(); };
            _deletePage.Click += delegate { DeletePage(); };
            _expand.FlatAppearance.BorderSize = 0;
            _expand.AccessibleName = "显示全部 16 个位置";
            _expand.Click += delegate
            {
                if (_dragging) return;
                _expanded = !_expanded;
                _tilesDirty = true;
                UpdateTiles();
            };
            ApplyAppearance();
            // 失焦自动收起依赖 Deactivate 事件；截图工具等全屏覆盖层可能
            // 吞掉失焦通知。加一个低频看门狗：可见且非编辑状态、失焦超过
            // 一小段宽限时间仍未收回时强制收起。
            _focusWatch.Interval = 500;
            _focusWatch.Tick += delegate
            {
                if (!_panelVisible || _editing || _menuActionPending || _dragging) return;
                if (Environment.TickCount - _shownTicks < 3000) return;
                if (!ContainsFocus) ClosePanel();
            };
            Deactivate += delegate
            {
                if (!_editing && !_dragging) BeginInvoke(new Action(CloseIfInactive));
            };
        }

        protected override bool ProcessCmdKey(ref Message message, Keys keyData)
        {
            if (_panelVisible && !_editing && !_menuActionPending && !_dragging && !MenuActive &&
                (keyData == (Keys.Control | Keys.C) || keyData == (Keys.Control | Keys.X) || keyData == (Keys.Control | Keys.V)))
            {
                var selected = PanelTransfer.Capture(_config, _config.ActivePageId, _selectedIndex);
                if (keyData == (Keys.Control | Keys.V)) PasteItem(selected);
                else CopyItem(selected, keyData == (Keys.Control | Keys.X));
                return true;
            }
            if (keyData == Keys.Escape && CanDismiss) { ClosePanel(); return true; }
            return base.ProcessCmdKey(ref message, keyData);
        }

        protected override bool ShowWithoutActivation { get { return _priming; } }

        protected override CreateParams CreateParams
        {
            get { var value = base.CreateParams; value.ClassStyle |= 0x20000; return value; }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
            var userFactor = _scale / _baseScale;
            using (var path = RoundedPath(new RectangleF(.5F * userFactor, .5F * userFactor,
                Width - userFactor, Height - userFactor), ScaleLogical(_cornerRadius)))
            using (var pen = new Pen(_line, userFactor)) e.Graphics.DrawPath(pen, path);
            using (var path = RoundedPath(new RectangleF(ScaleLogical(14), ScaleLogical(10),
                Width - ScaleLogical(28), ScaleLogical(30)), ScaleLogical(9)))
            using (var brush = new SolidBrush(_headerColor)) e.Graphics.FillPath(brush, path);
            using (var pen = new Pen(_line, userFactor))
                e.Graphics.DrawLine(pen, ScaleLogical(16), _previousPage.Top - ScaleLogical(8),
                    Width - ScaleLogical(16), _previousPage.Top - ScaleLogical(8));
        }

        internal static GraphicsPath RoundedPath(RectangleF bounds, float radius)
        {
            var path = new GraphicsPath();
            var d = Math.Min(radius * 2, Math.Min(bounds.Width, bounds.Height));
            path.AddArc(bounds.Left, bounds.Top, d, d, 180, 90);
            path.AddArc(bounds.Right - d, bounds.Top, d, d, 270, 90);
            path.AddArc(bounds.Right - d, bounds.Bottom - d, d, d, 0, 90);
            path.AddArc(bounds.Left, bounds.Bottom - d, d, d, 90, 90);
            path.CloseFigure();
            return path;
        }

        internal static int VisibleRows(PanelConfig config, bool expanded)
        {
            if (expanded) return 4;
            var last = config.Slots.FindLastIndex(item => item != null);
            return Math.Min(4, Math.Max(1, (last + 5) / 4));
        }

        private void ApplyAppearance()
        {
            var dark = false;
            try { dark = Convert.ToInt32(Microsoft.Win32.Registry.GetValue(
                @"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
                "AppsUseLightTheme", 1)) == 0; } catch { }
            var skin = PanelSkins.Resolve(_getSkin(), dark);
            if (_cornerRadius != skin.Radius) { _cornerRadius = skin.Radius; _tilesDirty = true; }
            BackColor = skin.Color("background"); ForeColor = skin.Color("text");
            _muted = skin.Color("muted"); _line = skin.Color("line");
            _headerColor = skin.Color("header");
            var hover = skin.Color("hover");
            if (SystemInformation.HighContrast)
            { BackColor = SystemColors.Window; ForeColor = _muted = SystemColors.WindowText;
              _line = SystemColors.WindowText; hover = SystemColors.Highlight; _headerColor = BackColor; }
            _count.ForeColor = _escape.ForeColor = _muted;
            ApplyNavigationAppearance(skin, hover);
            _heading.ForeColor = _expand.ForeColor = SystemInformation.HighContrast ? ForeColor : skin.Color("headerText");
            _heading.BackColor = _expand.BackColor = _headerColor;
            _expand.FlatAppearance.MouseOverBackColor = hover;
            _expand.FlatAppearance.MouseDownBackColor = hover;
            foreach (CompactTile tile in _tiles)
            {
                if (tile == null) continue;
                tile.BackColor = BackColor; tile.ForeColor = ForeColor;
                tile.MutedColor = _muted; tile.HoverColor = hover; tile.LineColor = _line;
                tile.CornerRadius = skin.TileRadius; tile.Underline = skin.Underline;
                tile.EmptyDashed = skin.EmptyDashed; tile.BuiltIn = skin.Id != null;
                tile.AccentColor = SystemInformation.HighContrast ? SystemColors.HighlightText : skin.Color("accent");
                tile.HoverLineColor = SystemInformation.HighContrast ? hover : skin.Color("hoverLine");
                tile.TileColor = SystemInformation.HighContrast ? BackColor : skin.Color("tile");
                tile.TileLineColor = SystemInformation.HighContrast ? _line : skin.Color("tileLine");
                tile.EmptyColor = SystemInformation.HighContrast ? BackColor : skin.Color("empty");
                tile.HoverTextColor = SystemInformation.HighContrast ? SystemColors.HighlightText : ForeColor;
                tile.Invalidate();
            }
            Invalidate(true);
        }

        public void RefreshRestoredLayout()
        {
            _configStamp = DateTime.MinValue;
            if (!_panelVisible || _dragging) return;
            ReloadConfigIfChanged();
            UpdateTiles();
        }

        public void RefreshAppearance()
        {
            if (IsDisposed) return;
            if (_dragging) { _tilesDirty = true; return; }
            if (InvokeRequired) { BeginInvoke(new Action(RefreshAppearance)); return; }
            ApplyDpiForPoint(_panelVisible
                ? new Point(Left + Width / 2, Top + Height / 2) : Cursor.Position);
            ApplyAppearance();
            if (_tilesDirty) UpdateTiles();
            else LayoutPanel();
        }

        private void LayoutPanel()
        {
            var center = new Point(Left + Width / 2, Top + Height / 2);
            var userFactor = _scale / _baseScale;
            ClientSize = new Size(ScaleLogical(LogicalWidth), ScaleLogical(138 + 88 * _visibleRows));
            _heading.Bounds = new Rectangle(ScaleLogical(20), ScaleLogical(12), ScaleLogical(230), ScaleLogical(28));
            var expandWidth = Math.Max((int)Math.Round(52 * userFactor), ScaleLogical(56));
            _expand.Bounds = new Rectangle(Width - ScaleLogical(14) - expandWidth,
                ScaleLogical(10), expandWidth, Math.Max((int)Math.Round(26 * userFactor), ScaleLogical(30)));
            _grid.Bounds = new Rectangle(ScaleLogical(14), ScaleLogical(44), Width - ScaleLogical(28), ScaleLogical(88 * _visibleRows));
            _count.Bounds = new Rectangle(ScaleLogical(20), Height - ScaleLogical(31), ScaleLogical(110), ScaleLogical(23));
            // Nine square buttons (five pages plus four actions) fit the
            // 340px footer without changing the panel or tile dimensions.
            const int navigationSize = 36, navigationGap = 2;
            var navTop = 57 + 88 * _visibleRows;
            var navLeft = 20;
            _previousPage.Bounds = new Rectangle(ScaleLogical(navLeft), ScaleLogical(navTop), ScaleLogical(navigationSize), ScaleLogical(navigationSize));
            navLeft += navigationSize + navigationGap;
            foreach (var control in _pageNumbers)
            {
                var width = control is PanelNavigationButton ? navigationSize : 18;
                control.Bounds = new Rectangle(ScaleLogical(navLeft), ScaleLogical(navTop), ScaleLogical(width), ScaleLogical(navigationSize));
                navLeft += width + navigationGap;
            }
            _nextPage.Bounds = new Rectangle(ScaleLogical(navLeft), ScaleLogical(navTop), ScaleLogical(navigationSize), ScaleLogical(navigationSize));
            _addPage.Bounds = new Rectangle(ScaleLogical(LogicalWidth - 20 - navigationSize * 2 - navigationGap), ScaleLogical(navTop), ScaleLogical(navigationSize), ScaleLogical(navigationSize));
            _deletePage.Bounds = new Rectangle(ScaleLogical(LogicalWidth - 20 - navigationSize), ScaleLogical(navTop), ScaleLogical(navigationSize), ScaleLogical(navigationSize));
            foreach (var button in NavigationButtons()) button.LayoutScale = _scale;
            _escape.Bounds = new Rectangle(Width - ScaleLogical(100), _count.Top, ScaleLogical(80), _count.Height);
            for (var row = 0; row < 4; row++)
                _grid.RowStyles[row].Height = row < _visibleRows ? ScaleLogical(88) : 0;
            var fontSize = Math.Max(11, (int)Math.Round(12 * _baseScale)) * userFactor;
            // Control.Font ignores equal-value assignments. Disposing the old
            // equal font would therefore leave the controls holding a dead GDI font.
            if (_panelFont == null || Math.Abs(_panelFont.Size - fontSize) > .01F)
            {
                var previousFont = _panelFont;
                _panelFont = new Font("Segoe UI", fontSize, FontStyle.Regular, GraphicsUnit.Pixel);
                Font = _panelFont;
                if (previousFont != null) previousFont.Dispose();
            }
            foreach (CompactTile tile in _tiles)
            { tile.Margin = new Padding(ScaleLogical(2)); tile.LayoutScale = _scale; tile.UserScale = userFactor; }
            var tileFontSize = Math.Max(9F, 10.5F * _baseScale) * userFactor;
            if (_tileFont == null || Math.Abs(_tileFont.Size - tileFontSize) > .01F)
            {
                var previousFont = _tileFont;
                _tileFont = new Font("Segoe UI", tileFontSize, FontStyle.Regular, GraphicsUnit.Pixel);
                foreach (var tile in _tiles) tile.Font = _tileFont;
                if (previousFont != null) previousFont.Dispose();
            }
            using (var path = RoundedPath(new RectangleF(0, 0, Width, Height), ScaleLogical(_cornerRadius)))
            { var old = Region; Region = new Region(path); if (old != null) old.Dispose(); }
            if (_panelVisible)
            {
                var area = Screen.FromPoint(center).WorkingArea;
                Location = new Point(Math.Max(area.Left, Math.Min(center.X - Width / 2, area.Right - Width)),
                    Math.Max(area.Top, Math.Min(center.Y - Height / 2, area.Bottom - Height)));
            }
            Invalidate();
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                _tooltip.Dispose();
                _focusWatch.Dispose();
                if (_panelFont != null) _panelFont.Dispose();
                if (_tileFont != null) _tileFont.Dispose();
            }
            base.Dispose(disposing);
        }

        public void ToggleAt(Point point)
        {
            Trace.WriteLine("CrossGestures quick panel toggle on UI thread: visible=" + _panelVisible);
            if (_panelVisible) ClosePanel();
            else ShowAt(point);
        }

        /// <summary>
        /// Create the high-DPI native surface and start icon loading before the
        /// first middle click. The no-activate, off-screen show prevents the
        /// 130-200 ms DWM allocation cost from appearing in user interaction.
        /// </summary>
        public void Prime(Point point)
        {
            if (_nativeWindowShownOnce || IsDisposed) return;
            try { ReloadConfigIfChanged(); }
            catch (Exception error) { ReportError(error.Message); return; }
            ApplyDpiForPoint(point);
            if (_tilesDirty) UpdateTiles();
            var desktop = SystemInformation.VirtualScreen;
            Location = new Point(desktop.Left - Width - 128,
                desktop.Top - Height - 128);
            _priming = true;
            try
            {
                Show();
                _nativeWindowShownOnce = true;
                NativeMethods.ShowWindow(Handle, ShowWindowCommands.Hide);
            }
            finally
            {
                _priming = false;
                _panelVisible = false;
                PublishInputState();
            }
            Trace.WriteLine("CrossGestures quick panel primed: size=" + Size +
                            ", dpi=" + _appliedDpi);
        }

        public void ShowAt(Point point)
        {
            if (_dragging) return;
            if (!_panelVisible)
            {
                var expanded = _getDefaultExpanded();
                if (_expanded != expanded) { _expanded = expanded; _tilesDirty = true; }
            }
            var timer = Stopwatch.StartNew();
            List<string> warnings;
            try { warnings = ReloadConfigIfChanged(); }
            catch (Exception error) { ReportError(error.Message); return; }
            var configMs = timer.ElapsedMilliseconds;
            ApplyDpiForPoint(point);
            ApplyAppearance();
            var dpiMs = timer.ElapsedMilliseconds - configMs;
            if (_tilesDirty) UpdateTiles();
            var tilesMs = timer.ElapsedMilliseconds - configMs - dpiMs;
            _shownTicks = Environment.TickCount;
            _focusWatch.Start();
            var area = Screen.FromPoint(point).WorkingArea;
            var left = Math.Max(area.Left, Math.Min(point.X - Width / 2, area.Right - Width));
            var top = Math.Max(area.Top, Math.Min(point.Y - Height / 2, area.Bottom - Height));
            Location = new Point(left, top);
            _panelVisible = true;
            PublishInputState();
            if (!_nativeWindowShownOnce)
            {
                Show();
                _nativeWindowShownOnce = true;
            }
            else NativeMethods.ShowWindow(Handle, ShowWindowCommands.Show);
            var showMs = timer.ElapsedMilliseconds - configMs - dpiMs - tilesMs;
            Activate();
            Trace.WriteLine("CrossGestures quick panel shown: bounds=" + Bounds +
                            " in " + timer.ElapsedMilliseconds + "ms" +
                            " (config=" + configMs + ", dpi=" + dpiMs +
                            ", tiles=" + tilesMs + ", show=" + showMs + ")");
            var changed = PanelVisibilityChanged;
            if (changed != null) changed(true);
            foreach (var warning in warnings) ReportError(warning);
        }

        public void ClosePanel()
        {
            if (_dragging) return;
            _focusWatch.Stop();
            if (!_panelVisible) return;
            _panelVisible = false;
            PublishInputState();
            if (ActiveItemMenu != null && !ActiveItemMenu.IsDisposed) ActiveItemMenu.Close();
            if (_nativeWindowShownOnce && IsHandleCreated)
                NativeMethods.ShowWindow(Handle, ShowWindowCommands.Hide);
            else Hide();
            Trace.WriteLine("CrossGestures quick panel hidden");
            var changed = PanelVisibilityChanged;
            if (changed != null) changed(false);
        }

        private List<string> ReloadConfigIfChanged()
        {
            if (_dragging) return new List<string>();
            var stamp = File.Exists(_store.Path)
                ? File.GetLastWriteTimeUtc(_store.Path)
                : DateTime.MinValue;
            if (_config != null && stamp == _configStamp)
                return new List<string>();
            var warnings = new List<string>();
            _config = _store.Load(warnings);
            _tilesDirty = true;
            _configStamp = File.Exists(_store.Path)
                ? File.GetLastWriteTimeUtc(_store.Path)
                : stamp;
            return warnings;
        }

        private Button CreateTile(int index)
        {
            var button = new CompactTile
            {
                Dock = DockStyle.Fill,
                Margin = new Padding(ScaleLogical(4)),
                Tag = index,
                Text = string.Empty,
                TextImageRelation = TextImageRelation.ImageAboveText,
                ImageAlign = ContentAlignment.MiddleCenter,
                TextAlign = ContentAlignment.BottomCenter,
                FlatStyle = FlatStyle.Flat,
                Image = PlusIcon(ScaleLogical(36)),
                Empty = true,
            };
            button.FlatAppearance.BorderSize = 0;
            _tooltip.SetToolTip(button, TileTooltip(null));
            button.AllowDrop = true;
            button.DragEnter += TileDragEnter;
            button.DragDrop += TileDragDrop;
            button.DragOver += TileDragEnter;
            button.MouseDown += TileMouseDown;
            button.MouseMove += TileMouseMove;
            button.Enter += delegate { SelectTile(index); };
            button.QueryContinueDrag += delegate(object sender, QueryContinueDragEventArgs e)
            { if (e.EscapePressed) e.Action = DragAction.Cancel; };
            button.MouseUp += TileMouseUp;
            button.MouseWheel += delegate(object sender, MouseEventArgs e) { OnMouseWheel(e); };
            var activationKey = Keys.None;
            // A screenshot dialog may consume Enter-down, then return focus
            // here before Enter-up. Only activate a key pressed on this tile.
            button.PreviewKeyDown += delegate(object sender, PreviewKeyDownEventArgs e)
            {
                if ((e.KeyCode == Keys.Enter || e.KeyCode == Keys.Space) && e.Modifiers == Keys.None &&
                    _panelVisible && button.Focused && !_editing && !_dragging)
                    activationKey = e.KeyCode;
            };
            button.LostFocus += delegate { activationKey = Keys.None; };
            button.KeyUp += delegate(object sender, KeyEventArgs e)
            {
                if (e.KeyCode == Keys.Enter || e.KeyCode == Keys.Space)
                {
                    var activate = activationKey == e.KeyCode && _panelVisible && button.Focused &&
                        !_editing && !_menuActionPending && !_dragging;
                    activationKey = Keys.None;
                    e.Handled = true;
                    if (activate)
                    { _suppressMouseUp = false; TileMouseUp(sender, new MouseEventArgs(MouseButtons.Left, 1, 0, 0, 0)); }
                }
            };
            return button;
        }

        private void UpdateTiles()
        {
            if (_config == null) return;
            if (_dragging) { _tilesDirty = true; return; }
            _grid.SuspendLayout();
            try
            {
                var size = ScaleLogical(36);
                _visibleRows = VisibleRows(_config, _expanded);
                if (_selectedIndex >= _visibleRows * 4) _selectedIndex = 0;
                for (var index = 0; index < PanelConfig.SlotCount; index++)
                {
                    var item = _config.Slots[index];
                    var button = _tiles[index];
                    button.Text = item == null ? "添加" : item.Label;
                    button.Image = item == null ? PlusIcon(size) : IconFor(item, size);
                    var tile = (CompactTile)button;
                    tile.Empty = item == null;
                    tile.Selected = index == _selectedIndex;
                    tile.CutPending = _clipboard != null && _clipboard.Cut &&
                        _clipboard.Source.PageId == _config.ActivePageId && _clipboard.Source.Index == index &&
                        Newtonsoft.Json.JsonConvert.SerializeObject(item) == Newtonsoft.Json.JsonConvert.SerializeObject(_clipboard.Source.Item);
                    tile.Invalidate();
                    button.Visible = index < _visibleRows * 4;
                    button.AccessibleName = item == null ? "添加第 " + (index + 1) + " 个快捷项" : item.Label;
                    _tooltip.SetToolTip(button, TileTooltip(item) + (tile.CutPending ? "\n已剪切，粘贴后移动" : ""));
                }
                _expand.Text = _expanded ? "完成" : "展开";
                _tooltip.SetToolTip(_expand, _expanded ? "收起末尾空行" : "显示全部 16 个位置");
                _count.Text = _config.Slots.Count(item => item != null) + " 个快捷项";
                var pageIndex = _config.Pages.FindIndex(page => page.Id == _config.ActivePageId);
                UpdatePageNumbers(pageIndex);
                _previousPage.Enabled = pageIndex > 0;
                _nextPage.Enabled = pageIndex + 1 < _config.Pages.Count;
                _deletePage.Enabled = _config.Pages.Count > 1;
                LayoutPanel();
            }
            finally { _grid.ResumeLayout(true); }
            _tilesDirty = false;
        }

        private void TileMouseUp(object sender, MouseEventArgs e)
        {
            if (_dragging) return;
            _dragSource = null;
            if (_suppressMouseUp) { _suppressMouseUp = false; return; }
            var button = (Button)sender;
            var index = (int)button.Tag;
            var item = _config.Slots[index];
            if (e.Button == MouseButtons.Right || (e.Button == MouseButtons.Left && item == null))
            {
                ShowItemMenu(button, index, item);
                return;
            }
            if (e.Button == MouseButtons.Left && item != null)
            {
                ClosePanel();
                Execute(item);
            }
        }

        private void SelectTile(int index)
        {
            _selectedIndex = index;
            for (var i = 0; i < _tiles.Length; i++)
            {
                if (_tiles[i] == null) continue;
                ((CompactTile)_tiles[i]).Selected = i == index;
                _tiles[i].Invalidate();
            }
        }

        private void TileMouseDown(object sender, MouseEventArgs e)
        {
            if (_dragging) return;
            _suppressMouseUp = false;
            var index = (int)((Control)sender).Tag;
            SelectTile(index);
            _dragSource = e.Button == MouseButtons.Left && !_editing && !_menuActionPending
                ? PanelTransfer.Capture(_config, _config.ActivePageId, index) : null;
            var size = SystemInformation.DragSize;
            _dragThreshold = new Rectangle(e.X - size.Width / 2, e.Y - size.Height / 2, size.Width, size.Height);
        }

        private void TileMouseMove(object sender, MouseEventArgs e)
        {
            if (_dragging || _dragSource == null || _dragSource.Item == null || e.Button != MouseButtons.Left || _dragThreshold.Contains(e.Location)) return;
            _dragging = true;
            _suppressMouseUp = true;
            _activeDragToken = _instanceToken + ":" + Guid.NewGuid().ToString("N");
            _focusWatch.Stop();
            PublishInputState();
            try
            {
                var data = new DataObject();
                data.SetData(InternalDragFormat, false, _activeDragToken);
                ((Control)sender).DoDragDrop(data, DragDropEffects.Move);
            }
            finally
            {
                _dragging = false; _dragSource = null; _activeDragToken = null;
                PublishInputState();
                if (_tilesDirty) RefreshAppearance();
                if (_panelVisible) { _shownTicks = Environment.TickCount; _focusWatch.Start(); }
            }
        }

        private bool IsInternalDrag(IDataObject data)
        {
            return _dragging && _dragSource != null && _dragSource.Item != null && data != null &&
                data.GetDataPresent(InternalDragFormat, false) &&
                string.Equals(data.GetData(InternalDragFormat, false) as string, _activeDragToken, StringComparison.Ordinal);
        }

        private void TileDragEnter(object sender, DragEventArgs e)
        {
            if (e.Data.GetDataPresent(InternalDragFormat, false))
            { e.Effect = IsInternalDrag(e.Data) ? DragDropEffects.Move : DragDropEffects.None; return; }
            e.Effect = !_dragging && e.Data.GetDataPresent(DataFormats.FileDrop) &&
                       e.Data.GetData(DataFormats.FileDrop) is string[] paths && paths.Length > 0
                ? DragDropEffects.Copy : DragDropEffects.None;
        }

        private void TileDragDrop(object sender, DragEventArgs e)
        {
            var index = (int)((Control)sender).Tag;
            if (e.Data.GetDataPresent(InternalDragFormat, false))
            {
                if (!IsInternalDrag(e.Data)) { e.Effect = DragDropEffects.None; return; }
                var source = _dragSource;
                var target = PanelTransfer.Capture(_config, _config.ActivePageId, index);
                if (source.SameLocation(target)) { e.Effect = DragDropEffects.None; return; }
                bool committed = false;
                PanelAction(delegate
                {
                    ApplyConfig(_store.Update(latest => PanelTransfer.MoveOrSwap(latest, source, target)));
                    SelectTile(index); committed = true;
                });
                e.Effect = committed ? DragDropEffects.Move : DragDropEffects.None;
                return;
            }
            if (!_dragging) HandleTileDrop(index, e.Data.GetData(DataFormats.FileDrop) as string[]);
        }

        internal void HandleTileDrop(int index, IList<string> paths)
        {
            if (_config == null || _dragging || paths == null || paths.Count == 0 || index < 0 || index >= PanelConfig.SlotCount) return;
            var target = PanelTransfer.Capture(_config, _config.ActivePageId, index);
            PanelAction(delegate
            {
                if (target.Item != null) throw new InvalidOperationException("第 " + (index + 1) + " 个格子已配置：请先右键删除，或拖到空格子。");
                var items = paths.Select(ItemForDroppedPath).Where(item => item != null).ToList();
                if (items.Count == 0) throw new InvalidOperationException("无法识别拖入的目标。");
                bool full = false;
                ApplyConfig(_store.Update(latest =>
                {
                    PanelTransfer.Check(latest, target);
                    var page = PanelTransfer.Page(latest, target.PageId);
                    var slot = index; var inserted = 0;
                    foreach (var item in items)
                    {
                        while (slot < PanelConfig.SlotCount && page.Slots[slot] != null) slot++;
                        if (slot >= PanelConfig.SlotCount) { full = true; break; }
                        page.Slots[slot++] = item; inserted++;
                    }
                    if (inserted > 0) latest.ActivePageId = target.PageId;
                    return inserted > 0;
                }));
                if (full) ReportError("没有更多空格子可以放置拖入的目标。");
            });
        }

        private static PanelItem ItemForDroppedPath(string path)
        {
            if (string.IsNullOrWhiteSpace(path)) return null;
            var extension = Path.GetExtension(path);
            var application = string.Equals(extension, ".exe", StringComparison.OrdinalIgnoreCase) ||
                              string.Equals(extension, ".lnk", StringComparison.OrdinalIgnoreCase);
            var type = Directory.Exists(path) ? PanelItemTypes.Folder
                : application ? PanelItemTypes.Application
                : File.Exists(path) ? PanelItemTypes.File : null;
            if (type == null) return null;
            var item = new PanelItem
            {
                Id = Guid.NewGuid().ToString("N"),
                Type = type,
                Target = path,
            };
            if (type == PanelItemTypes.Application)
            {
                var directory = Path.GetDirectoryName(path);
                if (!string.IsNullOrEmpty(directory)) item.WorkingDirectory = directory;
            }
            string reason;
            if (!PanelConfig.TryValidate(item, out reason)) return null;
            if (string.IsNullOrWhiteSpace(item.Label))
                item.Label = PanelConfig.DefaultLabel(item.Type, item.Target);
            return item;
        }

        private void ShowItemMenu(Control owner, int index, PanelItem item)
        {
            var pageId = _config.ActivePageId;
            var selected = PanelTransfer.Capture(_config, pageId, index);
            SelectTile(index);
            var menu = new PanelItemMenu(_scale);
            if (item == null)
            {
                AddCreateMenuItem(menu, pageId, index, "启动软件", PanelItemTypes.Application);
                AddCreateMenuItem(menu, pageId, index, "打开文件", PanelItemTypes.File);
                AddCreateMenuItem(menu, pageId, index, "打开文件夹", PanelItemTypes.Folder);
                AddCreateMenuItem(menu, pageId, index, "打开网址", PanelItemTypes.Url);
                AddCreateMenuItem(menu, pageId, index, "运行命令", PanelItemTypes.Command);
            }
            else
            {
                var edit = menu.Action("编辑", "edit");
                edit.Click += delegate { RunAfterMenuClosed(menu, delegate { EditPageItem(pageId, index, null); }); };
                menu.Items.Add(edit);
                menu.Separate();
                var copy = menu.Action("复制", "copy");
                copy.Click += delegate { RunAfterMenuClosed(menu, () => CopyItem(selected, false)); };
                var cut = menu.Action("剪切", "cut");
                cut.Click += delegate { RunAfterMenuClosed(menu, () => CopyItem(selected, true)); };
                menu.Items.Add(copy); menu.Items.Add(cut);
            }
            if (_clipboard != null)
            {
                if (item == null) menu.Separate();
                var paste = menu.Action("粘贴", "paste");
                paste.Click += delegate { RunAfterMenuClosed(menu, () => PasteItem(selected)); };
                menu.Items.Add(paste);
            }
            if (item != null)
            {
                menu.Separate();
                var delete = menu.Action("删除", "delete");
                delete.Click += delegate { RunAfterMenuClosed(menu, delegate
                {
                    PanelAction(delegate
                    {
                        ApplyConfig(_store.Update(latest =>
                        {
                            PanelTransfer.Check(latest, selected);
                            PanelTransfer.Page(latest, pageId).Slots[index] = null;
                            latest.ActivePageId = pageId;
                        }));
                    });
                }); };
                menu.Items.Add(delete);
            }
            _editing = true;
            ActiveItemMenu = menu;
            PublishInputState();
            menu.LocationChanged += delegate { PublishInputState(); };
            menu.SizeChanged += delegate { PublishInputState(); };
            menu.Closed += delegate
            {
                _editing = false;
                PublishInputState();
                // ToolStrip's modal filter still references the drop-down
                // during Closed. Disposing it synchronously can crash later
                // when a modal editor or settings window changes activation.
                BeginInvoke(new Action(delegate
                {
                    if (!menu.IsDisposed) menu.Dispose();
                    if (ReferenceEquals(ActiveItemMenu, menu)) ActiveItemMenu = null;
                    PublishInputState();
                    if (!_menuActionPending) CloseIfInactive();
                }));
            };
            menu.Show(owner, owner.PointToClient(Cursor.Position));
            PublishInputState();
            Trace.WriteLine("CrossGestures quick panel context menu shown: slot=" + index +
                            ", items=" + menu.Items.Count);
        }

        private void AddCreateMenuItem(
            PanelItemMenu menu, string pageId, int index, string text, string type)
        {
            var create = menu.Action(text, type);
            create.Click += delegate
            {
                RunAfterMenuClosed(menu, delegate { EditPageItem(pageId, index, type); });
            };
            menu.Items.Add(create);
        }

        private void RunAfterMenuClosed(ContextMenuStrip menu, Action action)
        {
            _menuActionPending = true;
            PublishInputState();
            menu.Close();
            BeginInvoke(new Action(delegate
            {
                try { action(); }
                finally { _menuActionPending = false; PublishInputState(); }
            }));
        }

        private void CloseIfInactive()
        {
            if (_panelVisible && !_editing && !_menuActionPending && !_dragging && !ContainsFocus)
                ClosePanel();
        }

        private void EditItem(int index, string initialType = null)
        {
            EditPageItem(_config.ActivePageId, index, initialType);
        }

        private void EditPageItem(string pageId, int index, string initialType)
        {
            _editing = true;
            PublishInputState();
            try
            {
                PanelAction(delegate
                {
                    var current = LoadPageForEdit(pageId).Slots[index];
                    using (var dialog = new PanelItemDialog(current, initialType))
                    {
                        if (dialog.ShowDialog(this) != DialogResult.OK) return;
                        ApplyConfig(_store.Update(latest =>
                        {
                            var page = PanelTransfer.Page(latest, pageId);
                            EnsureUnchanged(page.Slots[index], current);
                            page.Slots[index] = dialog.DeleteRequested ? null : dialog.ResultItem;
                            latest.ActivePageId = pageId;
                        }));
                    }
                });
            }
            finally
            {
                _editing = false;
                PublishInputState();
                if (_panelVisible) Activate();
            }
        }

        private static void EnsureUnchanged(PanelItem current, PanelItem expected)
        {
            if (Newtonsoft.Json.JsonConvert.SerializeObject(current) != Newtonsoft.Json.JsonConvert.SerializeObject(expected))
                throw new InvalidOperationException("此快捷项已在其他窗口中修改，请重新打开后编辑。");
        }

        private PanelConfig LoadPageForEdit(string pageId)
        {
            var latest = _store.Load();
            if (!latest.Pages.Any(page => page.Id == pageId))
                throw new InvalidOperationException("当前页面已被删除，请重新打开面板。");
            latest.ActivePageId = pageId;
            return latest;
        }

        private void ApplyConfig(PanelConfig latest)
        {
            if (_config == null || _config.ActivePageId != latest.ActivePageId) _selectedIndex = 0;
            _config = latest;
            // The lock is already released; force the next opening to reload
            // rather than stamping a newer writer's file onto this snapshot.
            _configStamp = DateTime.MinValue;
            _tilesDirty = true;
            UpdateTiles();
        }

        private void PanelAction(Action action)
        {
            try { action(); }
            catch (Exception error) { ReportError(error.Message); }
        }

        private bool CanChangePage { get { return _config != null && !_dragging && !_editing && !_menuActionPending && !MenuActive; } }

        internal static int[] PageNumbers(int current, int count)
        {
            if (count <= 5) return Enumerable.Range(1, count).ToArray();
            if (current <= 3) return new[] { 1, 2, 3, 0, count };
            if (current >= count - 2) return new[] { 1, 0, count - 2, count - 1, count };
            return new[] { 1, 0, current, 0, count };
        }

        private IEnumerable<PanelNavigationButton> NavigationButtons()
        {
            return new[] { _previousPage, _nextPage, _addPage, _deletePage }
                .Concat(_pageNumbers.OfType<PanelNavigationButton>());
        }

        private void ApplyNavigationAppearance(PanelSkin skin, Color hover)
        {
            foreach (var button in NavigationButtons())
            {
                button.BackColor = BackColor; button.ForeColor = ForeColor;
                button.SurfaceColor = SystemInformation.HighContrast ? BackColor : skin.Color("empty");
                button.HoverColor = SystemInformation.HighContrast ? BackColor : hover;
                button.LineColor = _line;
                button.AccentColor = SystemInformation.HighContrast ? ForeColor : skin.Color("accent");
                if (button == _addPage && !SystemInformation.HighContrast) button.SurfaceColor = hover;
                if (button == _deletePage) { button.SurfaceColor = BackColor; button.LineColor = BackColor; }
                button.Invalidate();
            }
            foreach (var label in _pageNumbers.OfType<Label>())
            { label.BackColor = BackColor; label.ForeColor = _muted; }
        }

        private void UpdatePageNumbers(int currentIndex)
        {
            // Reuse the five slots so a page switch does not dispose the
            // button currently dispatching its keyboard/mouse event.
            var numbers = PageNumbers(currentIndex + 1, _config.Pages.Count);
            for (var i = 0; i < numbers.Length; i++)
            {
                var number = numbers[i];
                var wantButton = number != 0;
                if (i >= _pageNumbers.Count || (_pageNumbers[i] is PanelNavigationButton) != wantButton)
                {
                    Control control;
                    if (wantButton)
                    {
                        var button = new PanelNavigationButton();
                        button.Click += delegate { SelectPage((string)button.Tag); };
                        control = button;
                    }
                    else control = new Label { Text = "…", TextAlign = ContentAlignment.MiddleCenter };
                    control.MouseWheel += delegate(object sender, MouseEventArgs e) { OnMouseWheel(e); };
                    if (i < _pageNumbers.Count)
                    {
                        var old = _pageNumbers[i];
                        Controls.Remove(old); old.Dispose(); _pageNumbers[i] = control;
                    }
                    else _pageNumbers.Add(control);
                    Controls.Add(control);
                }
                var item = _pageNumbers[i];
                item.TabIndex = 20 + i;
                if (!wantButton) continue;
                var page = _config.Pages[number - 1];
                var numbered = (PanelNavigationButton)item;
                numbered.CurrentPage = number == currentIndex + 1;
                numbered.Tag = page.Id; numbered.Text = number.ToString();
                numbered.AccessibleName = "第 " + number + " 页，共 " + _config.Pages.Count + " 页：" + page.Name +
                    (numbered.CurrentPage ? "，当前页" : "");
                // Page numbers and selection are already visible. A redundant
                // native tooltip can cover another number after live scaling.
                // Keep the full page name/count available to accessibility.
            }
            while (_pageNumbers.Count > numbers.Length)
            {
                var last = _pageNumbers[_pageNumbers.Count - 1];
                Controls.Remove(last); last.Dispose(); _pageNumbers.RemoveAt(_pageNumbers.Count - 1);
            }
            _previousPage.TabIndex = 19; _nextPage.TabIndex = 25; _addPage.TabIndex = 26; _deletePage.TabIndex = 27;
            var dark = BackColor.GetBrightness() < .5F;
            var skin = PanelSkins.Resolve(_getSkin(), dark);
            ApplyNavigationAppearance(skin, skin.Color("hover"));
        }

        private void SelectPage(string pageId)
        {
            if (!CanChangePage || _config.ActivePageId == pageId) return;
            PanelAction(delegate
            {
                ApplyConfig(_store.Update(latest =>
                {
                    PanelTransfer.Page(latest, pageId);
                    if (latest.ActivePageId == pageId) return false;
                    latest.ActivePageId = pageId;
                    return true;
                }));
            });
        }

        private void ChangePage(int direction)
        {
            if (!CanChangePage || direction == 0) return;
            var pageId = _config.ActivePageId;
            PanelAction(delegate
            {
                ApplyConfig(_store.Update(latest =>
                {
                    PanelTransfer.Page(latest, pageId);
                    var index = latest.Pages.FindIndex(page => page.Id == pageId);
                    var target = Math.Max(0, Math.Min(latest.Pages.Count - 1, index + Math.Sign(direction)));
                    if (target == index) return false;
                    latest.ActivePageId = latest.Pages[target].Id;
                    return true;
                }));
            });
        }

        private void AddPage()
        {
            if (!CanChangePage) return;
            PanelAction(delegate
            {
                ApplyConfig(_store.Update(latest =>
                {
                    var id = "page-" + Guid.NewGuid().ToString("N");
                    latest.Pages.Add(PanelConfig.NewPage(id, "第 " + (latest.Pages.Count + 1) + " 页"));
                    latest.ActivePageId = id;
                }));
            });
        }

        private void DeletePage()
        {
            if (!CanChangePage || _config.Pages.Count <= 1) return;
            var pageId = _config.ActivePageId;
            _editing = true; PublishInputState();
            try
            {
                if (MessageBox.Show(this, "删除当前页及其中的所有快捷项？", "删除页面",
                    MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
                PanelAction(delegate
                {
                    ApplyConfig(_store.Update(latest =>
                    {
                        var index = latest.Pages.FindIndex(page => page.Id == pageId);
                        if (index < 0) throw new InvalidOperationException("当前页面已被删除，请重新打开面板。");
                        if (latest.Pages.Count <= 1) return false;
                        latest.Pages.RemoveAt(index);
                        if (latest.ActivePageId == pageId) latest.ActivePageId = latest.Pages[Math.Max(0, index - 1)].Id;
                        return true;
                    }));
                });
            }
            finally { _editing = false; PublishInputState(); if (_panelVisible) Activate(); }
        }

        private void CopyItem(PanelSlotSnapshot source, bool cut)
        {
            if (source.Item == null || _dragging) return;
            PanelAction(delegate
            {
                _store.Update(latest => { PanelTransfer.Check(latest, source); return false; });
                _clipboard = new ClipboardEntry { Source = source, Cut = cut };
                _tilesDirty = true; UpdateTiles();
            });
        }

        private void PasteItem(PanelSlotSnapshot target)
        {
            var clipboard = _clipboard;
            if (clipboard == null || _dragging || (clipboard.Cut && clipboard.Source.SameLocation(target))) return;
            _editing = true; PublishInputState();
            try
            {
                if (target.Item != null && MessageBox.Show(this, "替换“" + target.Item.Label + "”？", "替换快捷项",
                    MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
                PanelAction(delegate
                {
                    var latest = _store.Update(config => PanelTransfer.Paste(config, clipboard.Source, target, clipboard.Cut));
                    if (clipboard.Cut && ReferenceEquals(_clipboard, clipboard)) _clipboard = null;
                    ApplyConfig(latest); SelectTile(target.Index);
                });
            }
            finally { _editing = false; PublishInputState(); if (_panelVisible) Activate(); }
        }

        protected override void OnMouseWheel(MouseEventArgs e)
        {
            if (e is HandledMouseEventArgs handled)
            { if (handled.Handled) return; handled.Handled = true; }
            if (e.Delta != 0) ChangePage(e.Delta < 0 ? 1 : -1);
        }

        private void Execute(PanelItem item)
        {
            try
            {
                string reason;
                if (!PanelConfig.TryValidate(item, out reason)) throw new InvalidDataException(reason);
                if (item.Type == PanelItemTypes.Command)
                {
                    using (var process = Process.Start(PanelCommand.CreateStartInfo(item))) { }
                    return;
                }
                if ((item.Type == PanelItemTypes.Application || item.Type == PanelItemTypes.File) &&
                    !File.Exists(item.Target)) throw new FileNotFoundException("目标文件不存在", item.Target);
                if (item.Type == PanelItemTypes.Folder && !Directory.Exists(item.Target))
                    throw new DirectoryNotFoundException("目标文件夹不存在：" + item.Target);
                if (item.Type == PanelItemTypes.Application && item.ActivateIfRunning &&
                    TryActivateRunningApplication(item.Target)) return;
                var target = item.Type == PanelItemTypes.Url && !string.IsNullOrWhiteSpace(item.Browser)
                    ? item.Browser : item.Target;
                var info = new ProcessStartInfo(target) { UseShellExecute = true };
                if (item.Type == PanelItemTypes.Application)
                {
                    info.Arguments = item.Arguments ?? string.Empty;
                    if (!string.IsNullOrWhiteSpace(item.WorkingDirectory))
                        info.WorkingDirectory = item.WorkingDirectory;
                    if (item.RunAsAdministrator) info.Verb = "runas";
                }
                else if (item.Type == PanelItemTypes.Url && !string.IsNullOrWhiteSpace(item.Browser))
                {
                    info.Arguments = QuoteArgument(item.Target);
                }
                using (var process = Process.Start(info)) { }
            }
            catch (Exception error)
            {
                ReportError("无法启动“" + item.Label + "”：" + error.Message);
            }
        }

        private static string QuoteArgument(string value)
        {
            return "\"" + (value ?? string.Empty).Replace("\"", "\\\"") + "\"";
        }

        private static bool TryActivateRunningApplication(string target)
        {
            var executable = ResolveShortcutTarget(target) ?? target;
            var processName = Path.GetFileNameWithoutExtension(executable);
            if (string.IsNullOrWhiteSpace(processName)) return false;
            foreach (var process in Process.GetProcessesByName(processName))
            {
                using (process)
                {
                    var window = process.MainWindowHandle;
                    if (window == IntPtr.Zero) continue;
                    NativeMethods.ShowWindow(window, 9);
                    if (NativeMethods.SetForegroundWindow(window)) return true;
                }
            }
            return false;
        }

        private static string ResolveShortcutTarget(string path)
        {
            if (!string.Equals(Path.GetExtension(path), ".lnk", StringComparison.OrdinalIgnoreCase))
                return null;
            var direct = ReadShortcutTarget(path);
            if (!string.IsNullOrWhiteSpace(direct) && File.Exists(direct)) return direct;

            // A copied desktop shortcut can outlive an application update or
            // directory rename. Match the shortcut name against the current
            // user/common Start Menu and use its live target. This fixes stale
            // links such as 微信.lnk (D:\WeChat) after Weixin moved to D:\Weixin.
            var name = Path.GetFileName(path);
            string bestTarget = null;
            var bestScore = int.MaxValue;
            foreach (var root in new[]
            {
                Environment.GetFolderPath(Environment.SpecialFolder.StartMenu),
                Environment.GetFolderPath(Environment.SpecialFolder.CommonStartMenu),
            })
            {
                if (string.IsNullOrWhiteSpace(root) || !Directory.Exists(root)) continue;
                try
                {
                    foreach (var candidate in Directory.EnumerateFiles(
                        root, name, SearchOption.AllDirectories))
                    {
                        var current = ReadShortcutTarget(candidate);
                        if (!string.IsNullOrWhiteSpace(current) && File.Exists(current))
                        {
                            var score = ShortcutTargetDistance(direct, current);
                            if (score < bestScore)
                            {
                                bestTarget = current;
                                bestScore = score;
                            }
                        }
                    }
                }
                catch (Exception) { }
            }
            return bestTarget ?? direct;
        }

        private static int ShortcutTargetDistance(string staleTarget, string candidateTarget)
        {
            var expected = Path.GetFileNameWithoutExtension(staleTarget ?? string.Empty)
                .ToLowerInvariant();
            var actual = Path.GetFileNameWithoutExtension(candidateTarget ?? string.Empty)
                .ToLowerInvariant();
            if (expected.Length == 0 || actual.Length == 0) return int.MaxValue - 1;
            var previous = Enumerable.Range(0, actual.Length + 1).ToArray();
            for (var row = 1; row <= expected.Length; row++)
            {
                var current = new int[actual.Length + 1];
                current[0] = row;
                for (var column = 1; column <= actual.Length; column++)
                {
                    var substitution = previous[column - 1] +
                        (expected[row - 1] == actual[column - 1] ? 0 : 1);
                    current[column] = Math.Min(Math.Min(
                        previous[column] + 1, current[column - 1] + 1), substitution);
                }
                previous = current;
            }
            return previous[actual.Length];
        }

        private static string ReadShortcutTarget(string path)
        {
            object shell = null;
            object shortcut = null;
            try
            {
                var shellType = Type.GetTypeFromProgID("WScript.Shell");
                if (shellType == null) return null;
                shell = Activator.CreateInstance(shellType);
                shortcut = shellType.InvokeMember("CreateShortcut",
                    System.Reflection.BindingFlags.InvokeMethod, null, shell,
                    new object[] { path });
                return shortcut == null ? null : Convert.ToString(shortcut.GetType().InvokeMember(
                    "TargetPath", System.Reflection.BindingFlags.GetProperty,
                    null, shortcut, null));
            }
            catch (Exception) { return null; }
            finally
            {
                if (shortcut != null && Marshal.IsComObject(shortcut)) Marshal.FinalReleaseComObject(shortcut);
                if (shell != null && Marshal.IsComObject(shell)) Marshal.FinalReleaseComObject(shell);
            }
        }

        private void ReportError(string message)
        {
            var notify = NotifyError;
            if (notify != null) notify(message);
        }

        internal string TooltipFor(Control control)
        {
            return _tooltip.GetToolTip(control);
        }

        private static string TileTooltip(PanelItem item)
        {
            if (item == null) return "右键新建格子，或把文件拖进来";
            var label = item.Type == PanelItemTypes.Application ? "启动软件"
                : item.Type == PanelItemTypes.File ? "打开文件"
                : item.Type == PanelItemTypes.Folder ? "打开文件夹"
                : item.Type == PanelItemTypes.Command ? "运行命令"
                : "打开网址";
            var detail = !string.IsNullOrWhiteSpace(item.Description)
                ? item.Description : label + "：" + item.Target;
            // Two lines can still truncate very long names; keep the full name
            // available on hover without losing the description/target hint.
            return string.IsNullOrWhiteSpace(item.Label) ? detail
                : item.Label + Environment.NewLine + detail;
        }

        private static Bitmap PlusIcon(int size)
        {
            lock (IconCache)
            {
                Image cached;
                if (IconCache.TryGetValue("plus|" + size, out cached))
                    return (Bitmap)cached;
                var bitmap = new Bitmap(size, size);
                using (var graphics = Graphics.FromImage(bitmap))
                {
                    graphics.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
                    using (var pen = new Pen(Color.FromArgb(150, 255, 255, 255), Math.Max(2f, size / 10f)))
                    {
                        var middle = size / 2f;
                        var inset = size / 4f;
                        graphics.DrawLine(pen, inset, middle, size - inset, middle);
                        graphics.DrawLine(pen, middle, inset, middle, size - inset);
                    }
                }
                IconCache["plus|" + size] = bitmap;
                return bitmap;
            }
        }

        private Image IconFor(PanelItem item, int size)
        {
            if (item.Type == PanelItemTypes.Command) return FallbackIcon(item.Type, size);
            var key = item.Type + "|" + item.Target + "|" + size;
            lock (IconCache)
            {
                Image cached;
                if (IconCache.TryGetValue(key, out cached)) return cached;
            }
            if (item.Type == PanelItemTypes.Url)
            {
                Image favicon;
                if (UrlFavicon.TryGetCachedImage(item.Target, size, out favicon))
                {
                    lock (IconCache) IconCache[key] = favicon;
                    return favicon;
                }
                RequestFavicon(item.Target);
            }
            else
            {
                QueueIconLoad(item, size);
            }
            // Shell icon extraction can block on shortcut handlers or network
            // locations. Never perform it on the UI path: show a stable fallback
            // immediately, then replace it when the background load completes.
            return FallbackIcon(item.Type, size);
        }

        private static Image FallbackIcon(string type, int size)
        {
            var key = "fallback|" + type + "|" + size;
            lock (IconCache)
            {
                Image cached;
                if (IconCache.TryGetValue(key, out cached)) return cached;
            }
            if (type == PanelItemTypes.Command)
            {
                var terminal = new Bitmap(size, size);
                using (var graphics = Graphics.FromImage(terminal))
                using (var pen = new Pen(Color.FromArgb(210, 220, 235), Math.Max(1.5F, size / 16F)))
                {
                    graphics.SmoothingMode = SmoothingMode.AntiAlias;
                    graphics.DrawRectangle(pen, size * .12F, size * .2F, size * .76F, size * .6F);
                    graphics.DrawLines(pen, new[] { new PointF(size * .25F, size * .36F), new PointF(size * .4F, size * .5F), new PointF(size * .25F, size * .64F) });
                    graphics.DrawLine(pen, size * .52F, size * .64F, size * .74F, size * .64F);
                }
                lock (IconCache) IconCache[key] = terminal;
                return terminal;
            }
            var fallback = type == PanelItemTypes.Folder ? SystemIcons.WinLogo
                : type == PanelItemTypes.Url ? SystemIcons.Information : SystemIcons.Application;
            var image = new Bitmap(fallback.ToBitmap(), new Size(size, size));
            lock (IconCache) IconCache[key] = image;
            return image;
        }

        private void QueueIconLoad(PanelItem item, int size)
        {
            var key = item.Type + "|" + item.Target + "|" + size;
            lock (_iconLoads)
            {
                if (!_iconLoads.Add(key)) return;
            }
            var snapshot = item.Clone();
            // Shortcut resolution uses WScript.Shell COM. Task.Run uses an MTA
            // worker where that shell object intermittently fails and leaves us
            // with the generic .lnk icon. Use a short-lived STA worker instead.
            var worker = new System.Threading.Thread(
                new System.Threading.ThreadStart(delegate
                {
                    try { LoadIconIntoCache(snapshot, size); }
                    finally
                    {
                        lock (_iconLoads) _iconLoads.Remove(key);
                    }
                }));
            worker.IsBackground = true;
            worker.SetApartmentState(System.Threading.ApartmentState.STA);
            worker.Start();
        }

        private void LoadIconIntoCache(PanelItem item, int size)
        {
            var key = item.Type + "|" + item.Target + "|" + size;
            lock (IconCache)
            {
                if (IconCache.ContainsKey(key)) return;
            }
            Image image = null;
            if (item.Type == PanelItemTypes.Url)
                UrlFavicon.TryGetCachedImage(item.Target, size, out image);
            else
                image = ExtractShellIcon(item, size);
            if (image == null) return;
            lock (IconCache) IconCache[key] = image;
            RefreshTileAfterIconLoad(item, size);
        }

        private void RefreshTileAfterIconLoad(PanelItem loadedItem, int size)
        {
            if (IsDisposed || !IsHandleCreated) return;
            try
            {
                BeginInvoke(new Action(delegate
                {
                    if (IsDisposed) return;
                    if (size != ScaleLogical(36))
                    {
                        _tilesDirty = true;
                        return;
                    }
                    for (var index = 0; index < PanelConfig.SlotCount; index++)
                    {
                        var item = _config == null ? null : _config.Slots[index];
                        if (item == null || !string.Equals(item.Type, loadedItem.Type,
                                StringComparison.OrdinalIgnoreCase) ||
                            !string.Equals(item.Target, loadedItem.Target,
                                StringComparison.OrdinalIgnoreCase)) continue;
                        _tiles[index].Image = IconFor(item, size);
                        if (_panelVisible) _tiles[index].Invalidate();
                    }
                }));
            }
            catch (InvalidOperationException) { }
        }

        private void RequestFavicon(string target)
        {
            lock (_faviconFetches)
            {
                if (!_faviconFetches.Add(target)) return;
            }
            UrlFavicon.FetchAsync(target, succeeded =>
            {
                lock (_faviconFetches) _faviconFetches.Remove(target);
                if (!succeeded)
                {
                    // Let a later display retry; network failures and captive
                    // portals must not poison this URL for the process lifetime.
                    _tilesDirty = true;
                    return;
                }
                lock (IconCache)
                {
                    foreach (var key in IconCache.Keys
                        .Where(value => value.StartsWith(
                            PanelItemTypes.Url + "|" + target + "|",
                            StringComparison.OrdinalIgnoreCase)).ToList())
                        IconCache.Remove(key);
                }
                RefreshTileAfterIconLoad(new PanelItem
                {
                    Type = PanelItemTypes.Url,
                    Target = target,
                }, ScaleLogical(36));
            });
        }

        private static Image ExtractShellIcon(PanelItem item, int size)
        {
            try
            {
                if (item.Type == PanelItemTypes.Application ||
                    item.Type == PanelItemTypes.File ||
                    item.Type == PanelItemTypes.Folder)
                {
                    var iconTarget = item.Target;
                    // A shortcut's shell handler can return the generic .lnk icon
                    // when queried off the Explorer thread. Prefer its resolved
                    // executable, which yields the actual application icon.
                    if (item.Type == PanelItemTypes.Application &&
                        string.Equals(Path.GetExtension(iconTarget), ".lnk",
                            StringComparison.OrdinalIgnoreCase))
                        iconTarget = ResolveShortcutTarget(iconTarget) ?? iconTarget;
                    if (item.Type == PanelItemTypes.Application && File.Exists(iconTarget))
                    {
                        // ExtractAssociatedIcon reads the executable's own icon
                        // resource. SHGetFileInfo can return only the generic EXE
                        // icon for launchers such as current Weixin builds.
                        using (var associated = Icon.ExtractAssociatedIcon(iconTarget))
                        {
                            if (associated != null)
                                return new Bitmap(associated.ToBitmap(), new Size(size, size));
                        }
                    }
                    var handle = GetShellIconHandle(iconTarget,
                        item.Type == PanelItemTypes.Folder);
                    if (handle == IntPtr.Zero && !string.Equals(
                        iconTarget, item.Target, StringComparison.OrdinalIgnoreCase))
                        handle = GetShellIconHandle(item.Target, false);
                    if (handle != IntPtr.Zero)
                    {
                        try
                        {
                            using (var icon = Icon.FromHandle(handle))
                                return new Bitmap(icon.ToBitmap(), new Size(size, size));
                        }
                        finally { DestroyIcon(handle); }
                    }
                }
            }
            catch (Exception) { }
            var fallback = item.Type == PanelItemTypes.Folder
                ? SystemIcons.WinLogo
                : item.Type == PanelItemTypes.Url ? SystemIcons.Information : SystemIcons.Application;
            return new Bitmap(fallback.ToBitmap(), new Size(size, size));
        }

        private static IntPtr GetShellIconHandle(string path, bool folder)
        {
            var info = new SHFILEINFO();
            // 已存在的目标交给 shell 解析（.lnk 快捷方式会解析出目标程序的
            // 真实图标，如微信）；目标不存在时按类型给默认图标兜底。
            var flags = SHGFI_ICON | SHGFI_LARGEICON;
            if (!File.Exists(path) && !Directory.Exists(path))
                flags |= SHGFI_USEFILEATTRIBUTES;
            var result = SHGetFileInfo(path,
                folder ? FILE_ATTRIBUTE_DIRECTORY : FILE_ATTRIBUTE_NORMAL,
                ref info, (uint)Marshal.SizeOf(typeof(SHFILEINFO)), flags);
            return result != IntPtr.Zero ? info.hIcon : IntPtr.Zero;
        }

        private void ApplyDpiForPoint(Point point)
        {
            uint dpiX = 96;
            uint dpiY = 96;
            try
            {
                var monitor = NativeMethods.MonitorFromPoint(point, 2);
                if (monitor == IntPtr.Zero ||
                    NativeMethods.GetDpiForMonitor(monitor, 0, out dpiX, out dpiY) != 0)
                    dpiX = dpiY = 96;
            }
            catch (DllNotFoundException) { dpiX = dpiY = 96; }
            catch (EntryPointNotFoundException) { dpiX = dpiY = 96; }
            var workingArea = Screen.FromPoint(point).WorkingArea.Size;
            var percent = NormalizeScalePercent(_getScalePercent());
            if (_appliedDpi == dpiX && _appliedWorkingAreaSize == workingArea &&
                _appliedScalePercent == percent) return;
            _appliedDpi = dpiX;
            _appliedWorkingAreaSize = workingArea;
            _appliedScalePercent = percent;
            _baseScale = CalculateLayoutScale(workingArea, dpiX);
            _scale = CalculatePanelScale(workingArea, dpiX, percent);
            SuspendLayout();
            _grid.SuspendLayout();
            try
            {
                _tilesDirty = true;
            }
            finally
            {
                _grid.ResumeLayout(false);
                ResumeLayout(false);
            }
            Trace.WriteLine("CrossGestures quick panel DPI: " + dpiX + ", scale=" + _scale);
        }

        internal static int NormalizeScalePercent(object value)
        {
            if (!(value is int) && !(value is long)) return 100;
            var percent = Convert.ToInt64(value);
            return percent >= 50 && percent <= 200 ? (int)percent : 100;
        }

        internal static float CalculatePanelScale(Size workingArea, uint dpiX, int percent)
        {
            var requested = CalculateLayoutScale(workingArea, dpiX) * (NormalizeScalePercent(percent) / 100F);
            // Reserve the four-row extent so expanding never changes scale or
            // moves tiles beyond the selected monitor's usable area.
            var fits = Math.Min(workingArea.Width / (float)LogicalWidth,
                workingArea.Height / (138F + 88F * 4));
            return Math.Min(requested, fits);
        }

        internal static float CalculateLayoutScale(Size workingArea, uint dpiX)
        {
            var dpiScale = Math.Max(1F, dpiX / 96F);
            var logicalShortEdge = Math.Min(
                workingArea.Width / dpiScale, workingArea.Height / dpiScale);
            var monitorScale = Math.Max(0.85F,
                Math.Min(1.25F, logicalShortEdge / 1080F));
            return dpiScale * monitorScale;
        }

        private int ScaleLogical(int value)
        {
            return Math.Max(1, (int)Math.Round(value * _scale));
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct SHFILEINFO
        {
            public IntPtr hIcon;
            public int iIcon;
            public uint dwAttributes;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)]
            public string szDisplayName;
        }

        private const uint SHGFI_ICON = 0x000000100;
        private const uint SHGFI_LARGEICON = 0x000000000;
        private const uint SHGFI_USEFILEATTRIBUTES = 0x000000010;
        private const uint FILE_ATTRIBUTE_NORMAL = 0x00000080;
        private const uint FILE_ATTRIBUTE_DIRECTORY = 0x00000010;

        private static class ShowWindowCommands
        {
            internal const int Hide = 0;
            internal const int Show = 5;
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
        private static extern IntPtr SHGetFileInfo(string path, uint fileAttributes,
            ref SHFILEINFO info, uint cbFileInfo, uint flags);

        [DllImport("user32.dll")]
        private static extern bool DestroyIcon(IntPtr handle);

        private static class NativeMethods
        {
            [DllImport("user32.dll")]
            internal static extern IntPtr MonitorFromPoint(Point point, uint flags);

            [DllImport("shcore.dll")]
            internal static extern int GetDpiForMonitor(
                IntPtr monitor, int dpiType, out uint dpiX, out uint dpiY);

            [DllImport("user32.dll")]
            internal static extern bool SetForegroundWindow(IntPtr window);

            [DllImport("user32.dll")]
            internal static extern bool ShowWindow(IntPtr window, int command);
        }
    }
}
