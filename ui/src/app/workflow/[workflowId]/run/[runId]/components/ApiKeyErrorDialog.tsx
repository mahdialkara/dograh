import { AlertCircle, Key } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";

interface ApiKeyErrorDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
    error: string | null;
    /** The API's machine-readable code for the failure, when it sent one. */
    errorCode: string | null;
    onNavigateToModelConfig: () => void;
}

/** A call could not start because the agent's model configuration is unusable. */
export const ApiKeyErrorDialog = ({
    open,
    onOpenChange,
    error,
    errorCode,
    onNavigateToModelConfig,
}: ApiKeyErrorDialogProps) => (
    <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="sm:max-w-md">
            <DialogHeader>
                <DialogTitle className="flex items-center gap-2">
                    <Key className="h-5 w-5 text-red-500" />
                    Model Configuration Error
                </DialogTitle>
                <DialogDescription className="pt-3" asChild>
                    <div className="flex items-start gap-2">
                        <AlertCircle className="h-4 w-4 text-muted-foreground mt-0.5 flex-shrink-0" />
                        <div className="text-sm space-y-1">
                            <p className="font-medium text-foreground">{error}</p>
                            {errorCode && (
                                <p className="text-muted-foreground">
                                    Check the provider keys and model names in this agent&apos;s configuration.
                                </p>
                            )}
                        </div>
                    </div>
                </DialogDescription>
            </DialogHeader>
            <DialogFooter>
                <Button variant="outline" onClick={() => onOpenChange(false)}>
                    Cancel
                </Button>
                <Button onClick={onNavigateToModelConfig}>
                    Go to Model Configurations
                </Button>
            </DialogFooter>
        </DialogContent>
    </Dialog>
);
