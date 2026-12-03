using System;
using System.Drawing;

namespace WGestures.Core
{
    public abstract class GestureContext// : MarshalByRefObject
    {
        public Point StartPoint;
        public Point EndPoint;

        public uint ProcId;
        public IntPtr WinId;

        // Window actions use the pointer target frozen at mouse-down even when
        // shortcuts/app matching prefer the foreground window. Null preserves
        // contexts supplied by older callers; zero means no target was captured.
        public IntPtr? WindowControlTarget;
        public uint WindowControlTargetProcessId;

        public GestureTriggerButton GestureButton;

        public abstract void ActivateTargetWindow();

    }
}